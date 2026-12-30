"""Runs the real gateway process in front of the real core."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

from tests import web_contract as c
from tests.harness import SRC, CoreProcess, Site

PURPOSE = "ember chat"
PROVIDER = "provider:test-model"


def empty_site(root: Path) -> Site:
    """A core with an owner and nothing else."""
    root.mkdir(mode=0o700)
    site = object.__new__(Site)
    site.core = CoreProcess(root / "data", root / "run")
    site.owner_file = root / "owner.credential"
    site.core.init(site.owner_file)
    site.core.start()
    site.owner = site.client("owner", site.owner_file.read_text().strip())
    return site


class Entry:
    """A gateway for the owner of ``site``. ``ember`` need not exist."""

    def __init__(self, site: Site, root: Path) -> None:
        self.site, self.root = site, root
        self.state = root / "web-state"
        self.web = root / "web"
        self.ember_socket = root / "ember.sock"
        self.state.mkdir(mode=0o700)
        self.web.mkdir()
        (self.web / "index.html").write_text("<!doctype html><title>Hearth</title>")
        (self.web / "app.js").write_text("export {};")
        self.process: subprocess.Popen[str] | None = None
        self.port = 0

    def spawn(self, *options: str) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "hearth.web.cli", "serve", "--state-dir", str(self.state),
                "--web-dir", str(self.web), "--ember-socket", str(self.ember_socket),
                "--port", str(self.port), *options,
            ],
            env={
                "PATH": os.environ["PATH"], "PYTHONPATH": SRC,
                "HEARTH_OWNER_SOCKET": str(self.site.core.owner_socket),
                "HEARTH_OWNER_CREDENTIAL_FILE": str(self.site.owner_file),
            },
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        CoreProcess.started.append(process)  # so that it is stopped with the cores
        return process

    def start(self, *options: str) -> None:
        self.process = self.spawn(*options)
        assert self.process.stderr is not None
        line = self.process.stderr.readline()
        assert line == "hearth-web: ready\n", line + self.process.stderr.read()
        self.port = listening_port(self.process.pid)

    def stop(self) -> str:
        """Stop it normally and return everything it wrote."""
        assert self.process is not None
        self.process.send_signal(signal.SIGTERM)
        out, err = self.process.communicate(timeout=20)
        assert self.process.returncode == 0
        return out + err

    def code(self) -> str:
        done = subprocess.run(
            [
                sys.executable, "-m", "hearth.web.cli", "login-code",
                "--state-dir", str(self.state),
            ],
            env={"PATH": os.environ["PATH"], "PYTHONPATH": SRC},
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        assert re.fullmatch(r"([0-9A-Z]{4}-){4}[0-9A-Z]{4}\n", done.stdout) and not done.stderr
        return done.stdout.strip()

    def browser(self) -> c.Browser:
        browser = c.Browser(self.port)
        assert browser.login(self.code()).status == 200
        return browser


def sockets(pid: int) -> list[tuple[str, int]]:
    """Address (as the kernel prints it) and port of every TCP listener of a process."""
    own = set()
    for item in Path(f"/proc/{pid}/fd").iterdir():
        if found := re.fullmatch(r"socket:\[(\d+)\]", os.readlink(item)):
            own.add(found.group(1))
    result = []
    for name in ("tcp", "tcp6"):
        for line in Path(f"/proc/{pid}/net/{name}").read_text().splitlines()[1:]:
            parts = line.split()
            if parts[3] == "0A" and parts[9] in own:
                address, port = parts[1].split(":")
                result.append((address, int(port, 16)))
    return result


def listening_port(pid: int) -> int:
    ((address, port),) = sockets(pid)
    assert address == "0100007F"
    return port


def share(browser: c.Browser, agent: str, memory: str, **changes: Any) -> list[str]:
    """Approve reading and the disclosure to the model, each after its own preview."""
    terms = {
        "agent_id": agent, "memory_id": memory, "version": 1, "purpose": PURPOSE,
        "fields": ["title", "body", "assertion_status"], "duration_seconds": 3600, **changes,
    }  # fmt: skip
    made = []
    for extra in ({"action": "read"}, {"action": "disclose", "recipient": PROVIDER}):
        shown = browser.do("POST", "/grants/preview", {**terms, **extra}, c.PREVIEW)
        body = {name: shown[name] for name in ("proposal", "digest")}
        made.append(browser.do("POST", "/grants", body, c.APPROVED, 201)["grant_id"])
    return made
