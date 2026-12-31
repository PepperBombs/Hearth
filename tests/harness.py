"""Runs the real core as a separate process and talks to it over real sockets."""

from __future__ import annotations

import os
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, ClassVar

import pytest

from hearth.client import CoreClient
from hearth.protocol import Channel, Message, encode_frame, handshake
from hearth.wire import Wire
from tests.history import old_claim
from tests.namespaces import lacking

SRC = str(Path(__file__).parents[1] / "src")


class CoreProcess:
    started: ClassVar[list[subprocess.Popen[str]]] = []

    def __init__(self, data: Path, runtime: Path, *options: str) -> None:
        self.data, self.runtime, self.options = data, runtime, options
        self.agent_socket = runtime / "agent" / "agent.sock"
        self.owner_socket = runtime / "owner" / "owner.sock"
        self.process: subprocess.Popen[str] | None = None

    @staticmethod
    def command(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hearth.core_cli", *args],
            env={"PATH": os.environ["PATH"], "PYTHONPATH": SRC},
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip

    def init(self, credential: Path) -> None:
        done = self.command(
            "init", "--data-dir", str(self.data), "--credential-out", str(credential)
        )
        assert done.returncode == 0, done.stderr
        assert credential.read_text().strip() not in done.stdout + done.stderr

    def spawn(self) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "hearth.core_cli", "serve",
                "--data-dir", str(self.data), "--runtime-dir", str(self.runtime),
                *(() if "--mode" in self.options else ("--mode", "single-user")), *self.options,
            ],
            env={"PATH": os.environ["PATH"], "PYTHONPATH": SRC},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        self.started.append(process)
        return process

    def start(self) -> None:
        self.process = self.spawn()
        assert self.process.stderr is not None
        line = self.process.stderr.readline()
        assert line == "hearth-core: ready\n", line + self.process.stderr.read()

    def refusal(self) -> str:
        """Start a core that must refuse, and return its message."""
        process = self.spawn()
        _, text = process.communicate(timeout=20)
        assert process.returncode == 1 and "ready" not in text, text
        return text

    @property
    def pid(self) -> int:
        assert self.process is not None
        return self.process.pid

    def stop(self) -> None:
        assert self.process is not None
        self.process.send_signal(signal.SIGTERM)
        assert self.process.wait(timeout=20) == 0

    def kill(self) -> None:
        assert self.process is not None
        self.process.kill()
        self.process.wait(timeout=20)

    def descriptors(self) -> int:
        return len(os.listdir(f"/proc/{self.pid}/fd"))

    @classmethod
    def kill_all(cls) -> None:
        while cls.started:
            process = cls.started.pop()
            process.kill()
            process.wait(timeout=20)
            if process.stderr is not None:
                process.stderr.close()


class Site:
    """A running core with an owner, agents A and B, an old decision D by A and private P."""

    PURPOSE = "project handover"
    SCOPE = "project:hearth"
    BODY = "Project decision: use local storage"
    PROVIDER = "provider:lab"  # declared behind both agents

    def __init__(self, root: Path) -> None:
        self.core = CoreProcess(root / "data", root / "run")
        self.db = root / "data" / "hearth.db"
        self.owner_file = root / "owner.credential"
        self.core.init(self.owner_file)
        self.core.start()
        self.owner = self.client("owner", self.owner_file.read_text().strip())
        self.owner.call("purpose_add", {"purpose": self.PURPOSE})
        self.owner.call("provider_add", {"recipient": self.PROVIDER})
        self.a_id, self.a_token = self.agent("agent-a", self.SCOPE)
        self.b_id, self.b_token = self.agent("agent-b")
        self.a = self.client("agent", self.a_token)
        self.b = self.client("agent", self.b_token)
        self.d = self.claim()
        private = self.memory(title="Private decision", body="Synthetic secret content")
        self.p = self.owner.call("memory_add", private)["memory_id"]

    def memory(self, **changes: Any) -> Message:
        return {
            "scope": self.SCOPE, "kind": "decision", "title": "Storage plan", "body": self.BODY,
            **changes,
        }  # fmt: skip

    def client(self, channel: Channel, token: str) -> CoreClient:
        path = self.core.agent_socket if channel == "agent" else self.core.owner_socket
        return CoreClient(path, channel, token)

    def agent(self, name: str, *scopes: str) -> tuple[str, str]:
        made = self.owner.call(
            "agent_add",
            {"name": name, "model_provider": self.PROVIDER, "propose_scopes": list(scopes)},
        )
        return made["agent_id"], made["token"]

    def claim(self, memory_id: str | None = None, **changes: Any) -> str:
        """A claim that A wrote when agents could still write; or the next version of one."""
        return old_claim(self.db, self.a_id, memory_id=memory_id, **self.memory(**changes))

    def read(self, **changes: Any) -> Message:
        return {
            "memory_id": self.d, "version": 1, "fields": ["body"], "purpose": self.PURPOSE,
            **changes,
        }  # fmt: skip

    def grant(self, **changes: Any) -> str:
        """Approve reading and disclosing, as an agent needs both. Returns the read grant."""
        read = self.grant_one(**changes)
        self.grant_one(**changes, action="disclose", recipient=self.PROVIDER)
        return read

    def grant_one(self, **changes: Any) -> str:
        terms = {"agent_id": self.b_id, "duration_seconds": 3600, **self.read(), **changes}
        shown = self.owner.call("grant_preview", terms)
        made = self.owner.call(
            "grant_approve", {"proposal": shown["proposal"], "digest": shown["digest"]}
        )
        return str(made["grant_id"])

    def propose(self, **changes: Any) -> dict[str, Any]:
        """A proposal by A, as the owner sees it, with what an approval of it needs."""
        before = {row["proposal_id"] for row in self.owner.call("proposal_list", {})["items"]}
        self.a.call("memory_propose", self.memory(**changes))
        rows = self.owner.call("proposal_list", {})["items"]
        (made,) = {row["proposal_id"] for row in rows} - before
        return self.approval(made)

    def approval(self, proposal_id: str) -> dict[str, Any]:
        shown = self.owner.call("proposal_get", {"proposal_id": proposal_id})
        return {
            "proposal_id": proposal_id, "digest": shown["digest"], "revoke_older_grants": False,
        }  # fmt: skip

    def raw(self, channel: Channel, token: str | None = None) -> Wire:
        """A bare connection; authenticated when a token is given."""
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        path = self.core.agent_socket if channel == "agent" else self.core.owner_socket
        sock.connect(str(path))
        wire = Wire(sock)
        if token is not None:
            wire.send(handshake(token), 5)
            assert wire.receive(5) == {"id": "", "ok": True, "result": {"protocol": 1}}
        return wire

    def audit(self) -> list[dict[str, Any]]:
        return table(self.db, "audit_events")

    def reasons(self) -> set[tuple[Any, ...]]:
        return {
            (row["actor_id"], row["action"], row["result"], row["reason"]) for row in self.audit()
        }


def send_descriptors(wire: Wire, message: Message, descriptors: list[int]) -> None:
    wire.sock.settimeout(5)
    socket.send_fds(wire.sock, [encode_frame(message)], descriptors)


def header(size: int) -> bytes:
    return struct.pack(">I", size)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def table(path: Path, name: str) -> list[dict[str, Any]]:
    conn = _connect(path)
    try:
        return [dict(row) for row in conn.execute(f"SELECT * FROM {name} ORDER BY rowid")]
    finally:
        conn.close()


def execute(path: Path, statement: str) -> None:
    conn = _connect(path)
    try:
        conn.execute(statement)
    finally:
        conn.close()


def stored(path: Path) -> dict[str, list[dict[str, Any]]]:
    """Every table except the audit log, which also grows on refusals."""
    conn = _connect(path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        names = [
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
    finally:
        conn.close()
    skipped = ("audit_events", "sqlite_sequence")
    return {name: table(path, name) for name in names if name not in skipped}


@contextmanager
def blocked_database(path: Path) -> Iterator[None]:
    """Hold SQLite's write lock, so the core's next transaction has to wait."""
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def database_users(path: Path) -> set[int]:
    """Processes with the database or its journal open, apart from this one."""
    found = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            links = [os.readlink(item) for item in (entry / "fd").iterdir()]
        except OSError:
            continue
        if any(link.startswith(str(path)) for link in links):
            found.add(int(entry.name))
    return found


def wait_until(condition: Callable[[], bool], timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not reached"
        time.sleep(0.01)


def require_namespaces() -> None:
    """Skip, visibly and as unverified, only if this host cannot separate users."""
    if missing := lacking():
        pytest.skip(f"UNVERIFIED, this host lacks: {missing}")
