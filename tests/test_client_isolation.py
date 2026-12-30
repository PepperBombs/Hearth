"""Clients hold no storage code, get no database path and never open the database."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import anyio
import pytest
from mcp import Client, StdioServerParameters

from tests.conftest import error_code
from tests.harness import SRC, Site, database_users, wait_until

STORAGE = (
    "sqlite3", "_sqlite3", "hearth.storage", "hearth.core", "hearth.audit", "hearth.policy",
    "hearth.agent_service", "hearth.owner_service", "hearth.transfer", "hearth.integration",
    "hearth.dispatch", "hearth.gate", "hearth.server",
)  # fmt: skip

# Runs before the client's own code and records what the interpreter opens.
RECORDER = """
import os, sys
_out = os.open(os.environ["RECORD_TO"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
def _hook(event, args):
    if event.startswith("sqlite3") or (event == "import" and args[0] in ("sqlite3", "_sqlite3")):
        os.write(_out, (event + "\\n").encode())
    elif event == "open" and isinstance(args[0], (str, bytes)):
        os.write(_out, ("open " + os.fsdecode(args[0]) + "\\n").encode())
sys.addaudithook(_hook)
"""


@pytest.mark.parametrize("module", ["hearth.mcp_server", "hearth.owner_cli", "hearth.web.cli"])
def test_clients_do_not_import_storage(module: str):
    code = f"import json, sys, {module}; print(json.dumps(sorted(sys.modules)))"
    done = subprocess.run(
        [sys.executable, "-c", code], env={"PYTHONPATH": SRC}, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    loaded = set(json.loads(done.stdout))
    assert module in loaded and not loaded & set(STORAGE)


def test_clients_accept_no_database_or_data_directory(tmp_path: Path):
    credential = tmp_path / "c"
    credential.write_text("x")
    credential.chmod(0o600)
    env = {
        "PYTHONPATH": SRC, "HEARTH_DB": str(tmp_path / "hearth.db"),
        "HEARTH_DATA_DIR": str(tmp_path), "HEARTH_AGENT_CREDENTIAL_FILE": str(credential),
        "HEARTH_OWNER_CREDENTIAL_FILE": str(credential),
    }  # fmt: skip

    def run(module: str, *args: str) -> subprocess.CompletedProcess[str]:
        command = [sys.executable, "-m", module, *args]
        return subprocess.run(command, env=env, input="", capture_output=True, text=True)

    bridge, owner = run("hearth.mcp_server"), run("hearth.owner_cli", "grants")
    assert bridge.returncode == 2 and "HEARTH_AGENT_SOCKET is not set" in bridge.stderr
    assert owner.returncode == 2 and "HEARTH_OWNER_SOCKET" in owner.stderr
    for option in ("--db", "--data-dir"):
        done = run("hearth.owner_cli", "--socket", "/nonexistent", option, "x", "grants")
        assert done.returncode == 2
    assert not (tmp_path / "hearth.db").exists()


def test_clients_never_open_the_database(tmp_path: Path):
    site = Site(tmp_path)
    site.grant()
    hooks, record = tmp_path / "hooks", tmp_path / "record"
    hooks.mkdir()
    (hooks / "sitecustomize.py").write_text(RECORDER)
    agent_file = tmp_path / "b.credential"
    agent_file.touch(0o600)
    agent_file.write_text(site.b_token)
    env = {
        "PYTHONPATH": f"{hooks}:{SRC}", "PYTHONUTF8": "1", "RECORD_TO": str(record),
        "HEARTH_AGENT_SOCKET": str(site.core.agent_socket),
        "HEARTH_AGENT_CREDENTIAL_FILE": str(agent_file),
        "HEARTH_OWNER_SOCKET": str(site.core.owner_socket),
        "HEARTH_OWNER_CREDENTIAL_FILE": str(site.owner_file),
    }  # fmt: skip

    def owner(*args: str) -> int:
        command = [sys.executable, "-m", "hearth.owner_cli", *args]
        return subprocess.run(command, env=env, capture_output=True, timeout=30).returncode

    # The recorder does notice a program that opens the database.
    probe = f"import sqlite3; open({str(site.db)!r}, 'rb'); sqlite3.connect({str(site.db)!r})"
    subprocess.run([sys.executable, "-c", probe], env=env, check=True)
    noticed = record.read_text()
    assert f"open {site.db}" in noticed and "sqlite3.connect" in noticed
    record.unlink()

    async def session() -> None:
        server = StdioServerParameters(
            command=sys.executable, args=["-m", "hearth.mcp_server"], env=env
        )
        async with Client(server) as client:
            result = await client.call_tool("memory_get", site.read())
            assert not result.is_error
            site.core.stop()
            result = await client.call_tool("memory_get", site.read())
            assert result.is_error and "unavailable" in str(result.content)

    assert owner("memory-search") == 0 and owner("export", str(tmp_path / "out.zip")) == 0
    anyio.run(session)
    assert owner("memory-search") == 1
    lines = record.read_text().splitlines()
    assert f"open {agent_file}" in lines and f"open {site.owner_file}" in lines
    assert not [line for line in lines if str(site.core.data) in line or "sqlite3" in line]


def test_only_the_core_has_the_database_open(tmp_path: Path):
    site = Site(tmp_path)
    site.grant()
    # Separate processes, so that their descriptors are visible in /proc.
    code = (
        "import sys; from pathlib import Path; from hearth.client import CoreClient\n"
        "client = CoreClient(Path(sys.argv[1]), 'agent', sys.stdin.readline().strip())\n"
        "while True: client.call('memory_list', {'purpose': 'project handover'})\n"
    )
    bridges = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(site.core.agent_socket)],
            env={"PYTHONPATH": SRC}, stdin=subprocess.PIPE, text=True,
        )
        for _ in range(2)
    ]  # fmt: skip
    seen: set[int] = set()
    try:
        for bridge in bridges:
            assert bridge.stdin is not None
            bridge.stdin.write(site.b_token + "\n")
            bridge.stdin.flush()

        def sample() -> bool:
            seen.update(database_users(site.db))
            return len(seen) > 0

        wait_until(sample, 10)
        for _ in range(40):
            sample()
        assert all(bridge.poll() is None for bridge in bridges)
    finally:
        for bridge in bridges:
            bridge.kill()
            bridge.wait()
            if bridge.stdin is not None:
                bridge.stdin.close()
    assert seen == {site.core.pid}


def test_credentials_stay_out_of_argv_logs_and_audit(tmp_path: Path):
    site = Site(tmp_path)
    tokens = [site.a_token, site.b_token, site.owner_file.read_text().strip()]
    assert error_code(site.client("owner", site.a_token).connect) == "unauthenticated"
    argv = Path(f"/proc/{site.core.pid}/cmdline").read_bytes().decode()
    environment = Path(f"/proc/{site.core.pid}/environ").read_bytes().decode()
    audit = json.dumps(site.audit())
    process = site.core.process
    site.core.stop()
    assert process is not None and process.stderr is not None
    log = process.stderr.read()
    raw = site.db.read_bytes()
    for token in tokens:
        assert token not in argv + environment + audit + log and token.encode() not in raw
    assert log == ""
    assert os.listdir(site.core.data) and not list(site.core.data.glob("*.log"))
