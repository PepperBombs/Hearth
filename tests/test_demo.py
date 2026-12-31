"""The demo's one command, with every service real and under its own user.

No model is installed here, which is a case of its own: all else has to work.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import anyio
import pytest
from mcp import Client, StdioServerParameters

from isolation import demo, demo_data
from isolation import environment as env
from tests import web_contract as c
from tests.harness import require_namespaces, wait_until

REPO = Path(__file__).parents[1]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


class Demo:
    def __init__(self, base: Path) -> None:
        self.home, self.web, self.model = base / "home", base / "web", base / "no-model"
        self.port = free_port()
        self.web.mkdir()
        (self.web / "index.html").write_text("<!doctype html><title>Hearth</title>")
        (self.web / "demo").mkdir()
        (self.web / "demo" / "canned.js").write_text("export {};")
        self.output = ""

    def run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        done = subprocess.run(
            [sys.executable, "-m", "isolation.demo", "--home", str(self.home), *arguments],
            cwd=REPO, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=100,
        )  # fmt: skip
        self.output = done.stdout + done.stderr
        return done

    def start(self) -> subprocess.CompletedProcess[str]:
        return self.run(
            "start", "--web-dir", str(self.web), "--model-dir", str(self.model),
            "--port", str(self.port),
        )  # fmt: skip

    def started(self) -> c.Browser:
        assert self.start().returncode == 0, self.output
        return self.login()

    def login(self) -> c.Browser:
        found = re.search(r"Sign-in code  (\S+)", self.output)
        assert found, self.output
        browser = c.Browser(self.port)
        assert browser.login(found[1]).status == 200
        return browser

    def client(self, name: str) -> StdioServerParameters:
        """As the printed configuration says, from a directory that has nothing to do with it."""
        shown = self.run("client-config", name, "--client", "generic")
        assert shown.returncode == 0 and "credential" not in shown.stdout, self.output
        found = json.loads(shown.stdout)["mcpServers"]["hearth"]
        return StdioServerParameters(
            command=found["command"], args=found["args"], env=found["env"], cwd="/"
        )

    def supervisor(self) -> int:
        return int(json.loads((self.home / "run.json").read_text())["pid"])

    def processes(self) -> list[str]:
        return list(self.running().values())

    def running(self) -> dict[int, str]:
        """Every process of this host that was started for this demo."""
        found = {}
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit() and int(entry.name) != os.getpid():
                try:
                    line = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode()
                except OSError:
                    continue
                if str(self.home) in line:
                    found[int(entry.name)] = line
        return found


@pytest.fixture
def place() -> Iterator[Demo]:
    require_namespaces()
    # Not pytest's directory: the mapped users have to get through it.
    base = Path(tempfile.gettempdir()) / f"hearth-demo-{secrets.token_hex(6)}"
    base.mkdir(mode=0o755)
    made = Demo(base)
    try:
        yield made
    finally:
        made.run("stop")
        assert made.processes() == []
        made.run("reset", "--yes")
        assert not (made.home / "site").exists()
        shutil.rmtree(base)


def titles(browser: c.Browser) -> set[str]:
    return {row["title"] for row in browser.all("/memories", c.MEMORIES)}


def test_the_demo_without_a_model_and_across_a_restart(place: Demo) -> None:
    done = place.start()
    assert done.returncode == 0, place.output
    # The missing model is said together with the command that installs it.
    assert f"hearth-ember setup --model-dir {place.model}" in done.stdout
    assert not place.model.exists()
    browser = place.login()
    seen = browser.get("/status", c.STATUS)
    assert seen["dev_fixture"] is False and seen["core"]["mode"] == "separated"
    assert (seen["ember"]["state"], seen["model"]["state"]) == ("ok", "missing")
    assert browser.send("GET", "/demo/canned.js").code == "not_found"

    sample = {row[2] for row in demo_data.OWNED} | {row[1] for row in demo_data.CLAIMED}
    assert titles(browser) == sample
    assert len(browser.all("/grant-requests", c.REQUESTS)) == 1
    assert browser.all("/grants", c.GRANTS) == []  # nothing is shared from the start

    talk = browser.do("POST", "/ember/conversations", {}, c.CONVERSATION, 201)
    path = f"/ember/conversations/{talk['conversation_id']}"
    assert browser.send("POST", f"/api/v1{path}/messages", {"text": "Are you there?"}).code == (
        "model_unavailable"
    )

    state = json.loads(place.run("status", "--json").stdout)
    assert state["checks"] == {
        "core": "ok", "gateway": "ok", "ember": "ok", "model": "missing",
    }  # fmt: skip
    assert place.start().returncode == 1 and "already running" in place.output
    assert place.run("reset", "--yes").returncode == 1 and "stop it first" in place.output

    # A code for a new tab ends nothing.
    assert place.run("login-code").returncode == 0
    tab = place.login()
    assert titles(tab) == titles(browser) == sample

    new = {
        "scope": "personal",
        "kind": "fact",
        "title": "New synthetic record",
        "body": "Synthetic",
    }
    browser.do("POST", "/memories", new, c.MEMORY, 201)
    assert len(place.processes()) > 4  # the control for the count of none
    before = time.monotonic()
    assert place.run("stop").returncode == 0 and "No process is left" in place.output
    assert time.monotonic() - before < demo.STOP_SECONDS  # asked to, and not killed
    assert place.processes() == [] and place.run("status").returncode == 3
    assert place.run("login-code").returncode == 1 and "not running" in place.output

    old = browser
    browser = place.started()
    assert "sample data" not in place.output
    assert titles(browser) == sample | {"New synthetic record"}
    assert browser.get(path, c.TRANSCRIPT)["conversation_id"] == talk["conversation_id"]
    assert old.refused("GET", "/memories") == "unauthenticated"

    secret = [browser.csrf or "-", "New synthetic record", demo_data.OWNED[0][3]]
    logs = "".join(file.read_text() for file in (place.home / "logs").iterdir())
    assert not any(text in logs for text in secret)
    assert (place.home / "logs").stat().st_mode & 0o777 == 0o700


def test_nothing_survives_a_killed_supervisor(place: Demo) -> None:
    place.started()
    os.kill(place.supervisor(), signal.SIGKILL)
    wait_until(lambda: place.processes() == [])
    assert place.run("status").returncode == 3
    assert place.run("stop").returncode == 0
    # The kernel ended Ember and the core as well, and all of them start again.
    browser = place.started()
    os.kill(place.supervisor(), signal.SIGTERM)  # as `stop` does
    wait_until(lambda: place.processes() == [], 30)
    assert browser.port == place.port


def test_a_frozen_core_is_told_and_does_not_hold_up_the_stop(place: Demo) -> None:
    browser = place.started()
    assert titles(browser)
    core = [pid for pid, line in place.running().items() if "/bin/hearth-core serve" in line
            and "isolation" not in line]  # fmt: skip
    assert len(core) == 1
    os.kill(core[0], signal.SIGSTOP)
    before = time.monotonic()
    assert browser.get("/status", c.STATUS)["core"]["state"] == "unavailable"
    assert browser.refused("GET", "/memories") == "core_unavailable"
    assert time.monotonic() - before < 15
    state = json.loads(place.run("status", "--json").stdout)
    assert state["checks"]["core"] == "unavailable" and state["checks"]["gateway"] == "ok"
    os.kill(core[0], signal.SIGCONT)
    wait_until(lambda: browser.get("/status", c.STATUS)["core"]["state"] == "ok")
    assert titles(browser)
    os.kill(core[0], signal.SIGSTOP)
    before = time.monotonic()
    assert place.run("stop").returncode == 0 and "No process is left" in place.output
    assert time.monotonic() - before < demo.STOP_SECONDS + 10
    assert place.processes() == []


def test_a_start_that_fails_leaves_nothing_behind(place: Demo, monkeypatch) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", place.port))
        taken.listen()
        assert place.start().returncode == 1 and "cannot be used" in place.output
        # The same, but noticed only by the gateway, after everything else was set up.
        reader, writer = os.pipe()
        process = subprocess.Popen(
            [sys.executable, "-m", "isolation.demo", "--home", str(place.home), "supervise",
             "--web-dir", str(place.web), "--model-dir", str(place.model),
             "--port", str(place.port), "--report", str(writer)],
            cwd=REPO, pass_fds=(writer,), stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )  # fmt: skip
        os.close(writer)
        with os.fdopen(reader) as lines:
            last = [json.loads(line) for line in lines][-1]
        assert "gateway ended early" in last["failed"]
        assert process.wait(30) == 1
        process.communicate()
        assert place.processes() == [] and not (place.home / "run.json").exists()
    # What was seeded by then stays, and the next start uses it.
    assert titles(place.started()) >= {demo_data.OWNED[0][2]}
    assert "sample data" not in place.output


def test_links_in_the_front_end_are_neither_followed_nor_changed(place: Demo) -> None:
    outside = place.home.parent / "private.json"
    outside.write_text("{}")
    outside.chmod(0o600)
    (place.web / "private.json").symlink_to(outside)
    (place.web / "more").symlink_to(place.home.parent)
    browser = place.started()
    assert outside.stat().st_mode & 0o777 == 0o600
    for path in ("/private.json", "/more/private.json"):
        assert browser.send("GET", path).code == "not_found"


def test_an_interrupted_first_start_begins_again(place: Demo) -> None:
    """Data is only kept once all of the sample was written."""
    demo._prepare_home(demo.Place(place.home))
    env.prepare_userns(place.home / "site")
    assert len(titles(place.started())) == len(demo_data.OWNED) + len(demo_data.CLAIMED)
    assert (place.home / "seeded").exists()


def test_the_data_stays_outside_the_repository(tmp_path: Path) -> None:
    with pytest.raises(demo.DemoError, match="outside the repository"):
        demo._prepare_home(demo.Place(REPO / "data" / "demo"))
    assert not (REPO / "data").exists()
    (tmp_path / "home").mkdir()  # exists, and is not ours
    with pytest.raises(demo.DemoError, match="not a directory of this demo"):
        demo._prepare_home(demo.Place(tmp_path / "home"))


def test_a_client_of_your_own(place: Demo) -> None:
    """Registered, started as its configuration says, and disconnected; without any page."""
    browser = place.started()
    ask = ("--provider", "provider:lab", "--purpose", "project work")
    assert place.run("connect", "laptop", *ask, "--propose-scope", "project:demo").returncode == 0
    assert "can read nothing yet" in place.output and "not checked" in place.output
    assert place.run("connect", "second", *ask).returncode == 1
    assert demo_data.AGENT in place.output and "disconnect" in place.output
    assert place.run("connect", "laptop", *ask).returncode == 1
    assert place.run("disconnect", "ember").returncode == 1  # not one of the two

    async def use() -> None:
        async with Client(place.client("laptop")) as client:
            tools = [tool.name for tool in (await client.list_tools()).tools]
            assert "memory_propose" in tools and "access_request" not in tools
            wish = {"scope": "project:demo", "kind": "decision", "title": "Release day",
                    "body": "Thursday"}  # fmt: skip
            assert not (await client.call_tool("memory_propose", wish)).is_error
            found = await client.call_tool("memory_search", {"query": "Release day"})
            assert (found.structured_content or {})["items"] == []

    anyio.run(use)
    (row,) = browser.all("/proposals", c.PROPOSALS)
    assert (row["agent_name"], row["title"]) == ("laptop", "Release day")

    # Room for the second one, which gets its own identity and credential.
    assert place.run("disconnect", demo_data.AGENT).returncode == 0, place.output
    assert place.run("connect", "second", *ask).returncode == 0, place.output
    assert place.run("connect", "third", *ask).returncode == 1

    async def both() -> None:
        async with Client(place.client("laptop")) as one, Client(place.client("second")) as other:
            assert len((await one.list_tools()).tools) > len((await other.list_tools()).tools)

    anyio.run(both)

    # Without the setting the core's own user is expected, and it is another one here.
    where = demo.Place(place.home)
    line = demo._role_command(where, "agent-a", "hearth-mcp")
    at = line.index("--") + 1
    line[at:at] = ["/usr/bin/env", "-u", "HEARTH_CORE_UID"]
    first = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    done = subprocess.run(line, cwd=REPO, input=json.dumps(first) + "\n", capture_output=True,
                          text=True, timeout=30)  # fmt: skip
    assert done.returncode == 1 and "HEARTH_CORE_UID is not set" in done.stderr
    assert "The credential was not sent." in json.loads(done.stdout)["error"]["message"]

    # A client that stays connected keeps nothing in use when the demo stops.
    found = place.client("laptop")
    left = subprocess.Popen([found.command, *found.args], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # fmt: skip
    assert left.stdin is not None and left.stdout is not None
    left.stdin.write(json.dumps(first | {"params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "x", "version": "1"}}}).encode() + b"\n")  # fmt: skip
    left.stdin.flush()
    assert b"result" in left.stdout.readline()
    assert place.run("stop").returncode == 0, place.output
    left.wait(10)
    left.communicate()
    done = subprocess.run([found.command, *found.args], input=json.dumps(first) + "\n",
                          capture_output=True, text=True, timeout=30)  # fmt: skip
    assert done.returncode == 1
    assert "the demo is not running" in json.loads(done.stdout)["error"]["message"]
