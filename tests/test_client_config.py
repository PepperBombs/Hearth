"""Starting ``hearth-mcp`` from a client: its configuration, and what it says if it cannot."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters

from hearth import client_config, mcp_server
from hearth.client import configured_core_uid
from hearth.model import MAX_UID
from tests.harness import SRC, Site

FIRST = {
    "jsonrpc": "2.0", "id": 7, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
               "clientInfo": {"name": "x", "version": "1"}},
}  # fmt: skip


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    made = Site(tmp_path)
    try:
        yield made
    finally:
        made.core.stop()


@pytest.fixture
def private(site: Site, tmp_path: Path) -> Path:
    path = tmp_path / "\u8bb0\u5fc6 b.credential"  # "memory", a name that is not ASCII
    path.touch(mode=0o600)
    path.write_text(site.b_token + "\n")
    return path


def entry(client: str, text: str) -> tuple[list[str], dict[str, str]]:
    """What the client would start, read as its documentation says."""
    if client == "codex":
        server = tomllib.loads(text)["mcp_servers"]["hearth"]
    elif client == "opencode":
        server = json.loads(text)["mcp"]["servers"]["hearth"]
        assert server["type"] == "local"
        return server["command"], server["environment"]
    else:
        server = json.loads(text)["mcpServers"]["hearth"]
    return [server["command"], *server["args"]], server["env"]


def config(*arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "hearth.mcp_server", "config", *arguments],
        env={"PYTHONPATH": SRC, **environment}, capture_output=True, text=True, timeout=30,
    )  # fmt: skip


@pytest.mark.parametrize("client", client_config.CLIENTS)
def test_the_printed_configuration_starts_the_server(
    site: Site, private: Path, client: str
) -> None:
    done = config("--client", client, "--socket", str(site.core.agent_socket),
                  "--credential-file", str(private))  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert site.b_token not in done.stdout + done.stderr
    command, environment = entry(client, done.stdout)
    assert environment == {
        "HEARTH_AGENT_SOCKET": str(site.core.agent_socket),
        "HEARTH_AGENT_CREDENTIAL_FILE": str(private), "HEARTH_CORE_UID": str(os.geteuid()),
    }  # fmt: skip
    # A client starts it in a folder with files of any name, which must not become the program.
    folder = private.parent / "project"
    folder.mkdir()
    for name in ("json.py", "anyio.py", "hearth.py"):
        (folder / name).write_text("raise SystemExit('taken from the project')\n")
    server = StdioServerParameters(
        command=command[0], args=command[1:], env=environment, cwd=folder
    )

    async def run() -> list[str]:
        async with Client(server) as session:
            return [tool.name for tool in (await session.list_tools()).tools]

    assert anyio.run(run) == ["memory_search", "memory_list", "memory_get"]


def test_a_configuration_is_refused_rather_than_wrong(tmp_path: Path) -> None:
    good = tmp_path / "c"
    good.touch(mode=0o600)
    good.write_text("made-up\n")
    shared = tmp_path / "shared"
    shared.write_text("made-up\n")
    shared.chmod(0o644)
    base = ["--client", "generic", "--socket", "/run/x"]
    assert config(*base, "--credential-file", str(good)).returncode == 0
    for wrong in (
        [*base, "--credential-file", str(shared)],
        [*base, "--credential-file", str(tmp_path / "missing")],
        [*base, "--credential-file", str(good), "--name", "a b"],
        [*base, "--credential-file", str(good), "--core-uid", "-1"],
        [*base, "--credential-file", str(good), "--core-uid", str(MAX_UID + 1)],
        ["--client", "generic", "--socket", "/run/${HOME}", "--credential-file", str(good)],
        ["--client", "generic", "--socket", "/run/{env:HOME}", "--credential-file", str(good)],
        ["--client", "generic", "--credential-file", str(good)],
    ):
        done = config(*wrong)
        assert (done.returncode, done.stdout) == (2, ""), wrong
        assert "made-up" not in done.stderr


# -- a server that cannot start ----------------------------------------------------------


def started(given: dict[str, str], *messages: Any) -> tuple[int, list[Any], str]:
    text = "".join(json.dumps(message) + "\n" for message in messages)
    done = subprocess.run(
        [sys.executable, "-m", "hearth.mcp_server"], env={"PYTHONPATH": SRC, **given},
        input=text, capture_output=True, text=True, timeout=30,
    )  # fmt: skip
    return done.returncode, [json.loads(line) for line in done.stdout.splitlines()], done.stderr


def test_a_client_is_told_why_nothing_starts(site: Site, private: Path) -> None:
    whole = {
        "HEARTH_AGENT_SOCKET": str(site.core.agent_socket),
        "HEARTH_AGENT_CREDENTIAL_FILE": str(private),
    }
    wrong = private.with_name("wrong")
    wrong.touch(mode=0o600)
    wrong.write_text("made-up\n")
    probe = {"jsonrpc": "2.0", "id": "p", "method": "server/discover", "params": {}}
    noise = [{"jsonrpc": "2.0", "method": "notifications/x"}, "text", 3]
    for change, status, says in (
        ({"HEARTH_AGENT_SOCKET": None}, 2, "HEARTH_AGENT_SOCKET is not set"),
        ({"HEARTH_AGENT_CREDENTIAL_FILE": None}, 2, "HEARTH_AGENT_CREDENTIAL_FILE is not set"),
        ({"HEARTH_AGENT_CREDENTIAL_FILE": str(wrong) + "-no"}, 2, "credential file cannot be read"),
        ({"HEARTH_AGENT_CREDENTIAL_FILE": str(wrong)}, 1, "unauthenticated"),
        ({"HEARTH_CORE_UID": ""}, 2, "HEARTH_CORE_UID is not a uid"),
        ({"HEARTH_CORE_UID": str(MAX_UID + 1)}, 2, "HEARTH_CORE_UID is not a uid"),
        ({"HEARTH_CORE_UID": str(os.geteuid() + 1)}, 1,
         "HEARTH_CORE_UID does not name the user the core runs as"),
        ({"HEARTH_AGENT_SOCKET": str(wrong)}, 1, "unavailable"),
    ):  # fmt: skip
        given = {key: value for key, value in {**whole, **change}.items() if value is not None}
        code, replies, errors = started(given, *noise, probe, FIRST, {**FIRST, "id": 8})
        assert (code, errors.count("\n")) == (status, 1) and says in errors, change
        assert [reply["id"] for reply in replies] == ["p", 7]
        for reply in replies:
            assert says in reply["error"]["message"]
            assert not any(
                secret in reply["error"]["message"] + errors
                for secret in (str(private.parent), site.b_token, "made-up", str(os.geteuid() + 1))
            )
        assert started(given) == (status, [], errors)  # a client that has gone gets nothing


def test_another_users_socket_gets_no_credential(
    private: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(tmp_path / "fake.sock"))
    listener.listen()
    listener.settimeout(0.2)
    try:
        code, replies, _ = started(
            {"HEARTH_AGENT_SOCKET": str(tmp_path / "fake.sock"),
             "HEARTH_AGENT_CREDENTIAL_FILE": str(private),
             "HEARTH_CORE_UID": str(os.geteuid() + 1)}, FIRST,
        )  # fmt: skip
        assert code == 1 and "The credential was not sent." in replies[0]["error"]["message"]
        received = []
        while True:
            try:
                accepted = listener.accept()[0]
            except TimeoutError:
                break
            accepted.settimeout(5)
            received.append(accepted.recv(100))
            accepted.close()
        assert received and set(received) == {b""}
    finally:
        listener.close()
    for value, uid in ((str(MAX_UID), MAX_UID), ("0", 0)):
        monkeypatch.setenv("HEARTH_CORE_UID", value)
        assert configured_core_uid() == uid
    for wrong in (str(MAX_UID + 1), "9" * 5000, " 1", "1\n"):
        monkeypatch.setenv("HEARTH_CORE_UID", wrong)
        with pytest.raises(ValueError):
            configured_core_uid()


def test_a_refused_start_waits_for_a_slow_client_but_not_for_ever(site: Site) -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", "from hearth import mcp_server as m; m.ANSWER_SECONDS = 1.0;"
         " raise SystemExit(m.main([]))"],
        env={"PYTHONPATH": SRC}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )  # fmt: skip
    try:
        assert process.wait(20) == 2  # its input is still open
        assert process.stdout is not None and process.stdout.read() == b""
    finally:
        process.kill()
        process.communicate()
    assert mcp_server.ANSWER_SECONDS == 10
