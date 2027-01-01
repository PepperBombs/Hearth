"""The real core, owner command and two MCP agents under four separate uids.

They run in an unprivileged user namespace of this host, with synthetic data.
That is not a deployment with host accounts, and the outer user, who owns the
namespace, can still read everything. Without the prerequisites these tests are
skipped, which means unverified, never passed.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters

from isolation import environment as env
from tests.harness import require_namespaces, wait_until
from tests.test_e2e import BODY, MISSING, PROVIDER, PURPOSE, SCOPE, SECRET, ok, refused

REPO = Path(__file__).parents[1]
PYTHON = "/usr/bin/python3.11"
CANARY = "SYNTHETIC_LAUNCHER_SECRET"

# Tries each thing for real and reports the kernel's answer.
PROBE = r"""
import ctypes, errno, json, os, signal, socket, sys
libc = ctypes.CDLL(None, use_errno=True)
def ptrace(pid):
    if libc.ptrace(16, pid, None, None) != 0:  # PTRACE_ATTACH
        raise OSError(ctypes.get_errno(), "")
    os.waitpid(pid, 0x40000000)
    libc.ptrace(17, pid, None, None)
def connect(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(path)
def bind(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(path)
    os.unlink(path)
def create(path):
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    os.unlink(path)
def rename(path):
    os.rename(path, path + ".moved")
    os.rename(path + ".moved", path)
actions = {
    "read": lambda path: open(path, "rb").read(1),
    "open": lambda path: open(path, "rb").close(),
    "write": lambda path: os.close(os.open(path, os.O_WRONLY)),
    "list": os.listdir, "connect": connect, "bind": bind, "create": create,
    "unlink": os.unlink, "chmod": lambda path: os.chmod(path, 0o777),
    "rename": rename,
    "ptrace": ptrace, "signal": lambda pid: os.kill(pid, 0),
    "terminate": lambda pid: os.kill(pid, signal.SIGTERM),
}
answers = []
for action, target in json.load(sys.stdin):
    try:
        actions[action](target)
        answers.append("allowed")
    except OSError as error:
        answers.append(errno.errorcode[error.errno])
print(json.dumps([[os.getuid(), os.getgid(), sorted(os.getgroups())], answers]))
"""

# Started as the supervisor in the namespace of a process, becomes a role there.
BECOME = """
import os, sys
uid, gid, *groups = map(int, sys.argv[1].split(","))
os.setgroups(groups)
os.setgid(gid)
os.setuid(uid)
os.execv(sys.executable, [sys.executable, "-I", "-c", sys.argv[2]])
"""


class Separated:
    """A bootstrapped layout with the real core running as its own user."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.db = root / "data" / "hearth.db"
        self.owner_dir = root / "owner"
        self.owner_socket = str(root / "runtime" / "owner" / "owner.sock")
        self.agent_socket = str(root / "runtime" / "agent" / "agent.sock")
        self.log = ""
        self.wrapper: subprocess.Popen[str] | None = None

    @staticmethod
    def isolation(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "isolation", *args], cwd=REPO, input=stdin,
            env={**os.environ, CANARY: "synthetic"}, capture_output=True, text=True, timeout=40,
        )  # fmt: skip

    def bootstrap(self) -> None:
        """The host was found able to do this, so any failure is a real one."""
        for args in (("prepare", "--mode", "userns"), ("bootstrap",)):
            done = self.isolation(*args, "--root", str(self.root))
            assert done.returncode == 0, done.stderr
            self.log += done.stdout + done.stderr

    def spawn(self, *options: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [sys.executable, "-m", "isolation", "serve", "--root", str(self.root), *options],
            cwd=REPO, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip

    def start(self) -> None:
        self.wrapper = self.spawn()
        assert self.wrapper.stderr is not None
        line = self.wrapper.stderr.readline()
        assert line == "hearth-core: ready\n", line + self.wrapper.stderr.read()

    def stop(self) -> None:
        assert self.wrapper is not None and self.wrapper.stderr is not None
        self.wrapper.send_signal(signal.SIGTERM)
        self.log += self.wrapper.communicate(timeout=20)[1]
        assert self.wrapper.returncode == 0, self.log
        self.wrapper = None

    @property
    def core_pid(self) -> int:
        assert self.wrapper is not None
        return children(self.wrapper.pid)[0]

    def destroy(self) -> None:
        if self.wrapper is not None:
            self.wrapper.kill()
            self.wrapper.communicate(timeout=20)
        done = self.isolation("destroy", "--root", str(self.root))
        assert done.returncode == 0 and not self.root.exists(), done.stderr

    def role(self, role: str, *command: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        args = ("run-role", "--root", str(self.root), "--role", role, "--", *command)
        return self.isolation(*args, stdin=stdin)

    def program(self, name: str) -> str:
        return str(self.root / "app" / "bin" / name)

    def command(self, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        return self.role("owner", self.program("hearth-owner"), *args, stdin=stdin)

    def owner(self, *args: str, stdin: str = "") -> Any:
        done = self.command(*args, stdin=stdin)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout) if done.stdout.strip() else None

    def agent(self, role: str, *extra: str, provider: str = PROVIDER) -> str:
        """Register an agent and hand its credential to that agent only."""
        handoff = f"{role}.handoff"
        made = self.owner(
            "agent-add", "--name", role, "--provider", provider,
            "--credential-out", str(self.owner_dir / handoff),
            "--uid", str(env.ROLE_ID[role]), *extra,
        )  # fmt: skip
        done = self.isolation(
            "hand-over", "--root", str(self.root), "--name", handoff, "--agent", role
        )
        assert done.returncode == 0, done.stderr
        self.log += done.stdout + done.stderr
        return str(made["agent_id"])

    def approve(self, *args: str) -> str:
        done = self.command("grant-approve", *args, stdin="approve\n")
        assert done.returncode == 0, done.stderr
        _, end = json.JSONDecoder().raw_decode(done.stdout)
        return str(json.loads(done.stdout[end:])["grant_id"])

    def accept(self) -> dict[str, Any]:
        """Approve the only proposal that waits, as it is."""
        (waiting,) = [row for row in self.owner("proposals") if row["state"] == "pending"]
        done = self.command("proposal-approve", waiting["proposal_id"], stdin="approve\n")
        assert done.returncode == 0, done.stderr
        _, end = json.JSONDecoder().raw_decode(done.stdout)
        made: dict[str, Any] = json.loads(done.stdout[end:])
        return made

    @asynccontextmanager
    async def session(self, role: str):
        server = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m", "isolation", "run-role", "--root", str(self.root), "--role", role,
                "--", self.program("hearth-mcp"),
            ],
            cwd=REPO,
        )  # fmt: skip
        async with Client(server) as client:
            yield client

    def probe(self, role: str, *attempts: tuple[str, Any]) -> list[str]:
        done = self.role(role, PYTHON, "-I", "-c", PROBE, stdin=json.dumps(attempts, default=str))
        return self._answers(role, done)

    def probe_inside(self, role: str, pid: int, *attempts: tuple[str, Any]) -> list[str]:
        """Make the attempts from inside the user namespace of a process.

        ``run-role`` gives every role its own user and pid namespace. There, the
        kernel refuses tracing even for equal uids, and other roles have no pid
        at all. Only here does the uid decide, as between accounts of a host.
        """
        done = subprocess.run(
            [
                "/usr/bin/nsenter", "--user", "--preserve-credentials", "--target", str(pid),
                PYTHON, "-I", "-c", BECOME, ",".join(map(str, identity(role))), PROBE,
            ],
            input=json.dumps(attempts, default=str), capture_output=True, text=True, timeout=20,
        )  # fmt: skip
        return self._answers(role, done)

    @staticmethod
    def _answers(role: str, done: subprocess.CompletedProcess[str]) -> list[str]:
        assert done.returncode == 0, done.stderr
        who, answers = json.loads(done.stdout)
        uid, gid, *groups = identity(role)
        assert who == [uid, gid, groups]  # a probe as somebody else proves nothing
        return list(answers)

    def login(self, role: str, credential: Path) -> tuple[int, str]:
        """Start the real bridge as ``role`` with a credential file, then end it."""
        done = self.role(
            role, "/usr/bin/env", f"HEARTH_AGENT_CREDENTIAL_FILE={credential}",
            f"HEARTH_AGENT_SOCKET={self.agent_socket}",
            f"HEARTH_CORE_UID={env.ROLE_ID['core']}", self.program("hearth-mcp"),
        )  # fmt: skip
        assert done.stdout == ""
        return done.returncode, done.stderr.strip()

    def token(self, role: str) -> str:
        return self.role(role, "/usr/bin/cat", str(self.credential(role))).stdout.strip()

    def plant(self, role: str, path: Path, text: str) -> Path:
        """Give ``role`` a private file, as if it had got hold of the text."""
        code = (
            "import os, sys\n"
            "with open(os.open(sys.argv[1], os.O_CREAT | os.O_WRONLY, 0o600), 'w') as file:\n"
            "    file.write(sys.stdin.read())\n"
        )
        done = self.role(role, PYTHON, "-I", "-c", code, str(path), stdin=text)
        assert done.returncode == 0, done.stderr
        return path

    def credential(self, role: str) -> Path:
        return (
            self.owner_dir if role == "owner" else self.root / "agents" / role
        ) / "credential"


def identity(role: str) -> list[int]:
    """Uid, gid and supplementary groups; the supervisor is the outer user."""
    if role == "supervisor":
        return [0, 0]
    return [env.ROLE_ID[role], env.ROLE_GID[role], *env.ROLE_GROUPS[role]]


def on_process(pid: int) -> list[tuple[str, Any]]:
    return [
        ("list", f"/proc/{pid}/fd"), ("read", f"/proc/{pid}/environ"),
        ("open", f"/proc/{pid}/mem"), ("ptrace", pid), ("signal", pid),
    ]  # fmt: skip


def refusals(answers: list[str]) -> bool:
    return set(answers) <= {"EACCES", "EPERM"}


def children(pid: int) -> list[int]:
    """The role's processes below a launcher, without the launcher's own.

    PID 1 of the role's namespace still belongs to the launcher.
    """
    found = []
    for task in Path(f"/proc/{pid}/task").iterdir():
        for child in map(int, (task / "children").read_text().split()):
            status = Path(f"/proc/{child}/status").read_text()
            numbers = next(line for line in status.splitlines() if line.startswith("NSpid:"))
            inner = numbers.split()[2:]
            found += [child] if inner and inner[-1] != "1" else []
            found += children(child)
    return found


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False


@pytest.fixture
def lab() -> Iterator[Separated]:
    # Not tmp_path: the mapped users could not enter pytest's private directory.
    require_namespaces()
    lab = Separated(Path(tempfile.gettempdir()) / f"hearth-real-{secrets.token_hex(8)}")
    try:
        lab.bootstrap()
        lab.start()
        lab.owner("purpose-add", PURPOSE)
        lab.owner("provider-add", PROVIDER)
        yield lab
    finally:
        if lab.root.exists():
            lab.destroy()


def test_seven_steps_between_separate_users(lab: Separated) -> None:
    a_id = lab.agent("agent-a", "--propose-scope", SCOPE)
    b_id = lab.agent("agent-b", "--may-request-access")
    private = lab.owner(
        "memory-add", "--scope", SCOPE, "--kind", "decision", "--title", "Private decision",
        "--body-file", "-", stdin=SECRET,
    )["memory_id"]  # fmt: skip
    read = {"version": 1, "fields": ["body"], "purpose": PURPOSE}
    decision = {"kind": "decision", "title": "Storage plan", "body": BODY}

    async def proposed() -> None:
        async with lab.session("agent-a") as a:
            refusal = await refused(a, "memory_add", scope=SCOPE, **decision)
            assert refusal["error"]["code"] == "propose_instead"
            await ok(a, "memory_propose", scope=SCOPE, **decision)

    anyio.run(proposed)
    shared = lab.accept()["memory_id"]

    async def before_approval() -> str:
        async with lab.session("agent-b") as b:
            errors = [
                await refused(b, "memory_get", memory_id=item, **read)
                for item in (shared, private, MISSING)
            ]
            assert errors[0] == errors[1] == errors[2]
            assert (await ok(b, "memory_list", purpose=PURPOSE))["total"] == 0
            asked = await ok(b, "access_request", memory_id=shared, **read)
            await refused(b, "grant_approve", access_request_id=asked["access_request_id"])
            return str(asked["access_request_id"])

    request = anyio.run(before_approval)
    grant = lab.approve("--request", request)

    async def one_is_not_enough() -> None:
        async with lab.session("agent-b") as b:
            await refused(b, "memory_get", memory_id=shared, **read)

    anyio.run(one_is_not_enough)
    terms = ("--memory", shared, "--version", "1", "--field", "body", "--purpose", PURPOSE,
             "--expires-in", "3600")  # fmt: skip
    disclose = ("--action", "disclose", "--recipient", PROVIDER)
    lab.approve("--agent", b_id, *terms, *disclose)
    lab.approve("--agent", a_id, *terms)  # A has to read what it wants changed
    lab.approve("--agent", a_id, *terms, *disclose)

    async def shared_until_revoked() -> None:
        async with lab.session("agent-a") as a, lab.session("agent-b") as b:
            got = await ok(b, "memory_get", memory_id=shared, **read)
            assert got["fields"] == {"body": BODY}
            hits = await ok(b, "memory_search", query="decision", purpose=PURPOSE)
            assert [item["memory_id"] for item in hits["items"]] == [shared]
            await refused(b, "memory_get", memory_id=shared, **{**read, "fields": ["title"]})
            await refused(b, "memory_get", memory_id=private, **read)
            await refused(a, "memory_get", memory_id=private, **read)
            await ok(
                a, "memory_propose_update", memory_id=shared, base_version=1, purpose=PURPOSE,
                **{**decision, "body": "A new decision"},
            )  # fmt: skip
            assert (await anyio.to_thread.run_sync(lab.accept))["version"] == 2
            await refused(b, "memory_get", memory_id=shared, **{**read, "version": 2})
            await anyio.to_thread.run_sync(lab.owner, "grant-revoke", grant)
            await refused(b, "memory_get", memory_id=shared, **read)
            assert (await ok(b, "memory_search", query="decision", purpose=PURPOSE))["total"] == 0

    anyio.run(shared_until_revoked)
    arguments = Path(f"/proc/{lab.core_pid}/cmdline").read_text()
    lab.stop()
    lab.start()

    async def after_restart() -> None:
        async with lab.session("agent-b") as b:
            await refused(b, "memory_get", memory_id=shared, **read)

    anyio.run(after_restart)
    history = lab.owner("memory-history", shared)
    assert [row["body"] for row in history] == [BODY, "A new decision"]
    audit = lab.owner("audit")
    reasons = {(row["actor_id"], row["action"], row["result"], row["reason"]) for row in audit}
    assert (a_id, "proposal.create", "allowed", "waits_for_owner") in reasons
    assert (a_id, "memory.add", "denied", "direct_write_removed") in reasons
    assert (b_id, "memory.read.deliver", "released", "grant_valid") in reasons
    assert (b_id, "memory.read.prepare", "denied", "grant_revoked") in reasons
    assert not any(row["actor_id"] is None for row in audit)  # no failed handshake
    lab.stop()
    dump = json.dumps(audit, ensure_ascii=False)
    for text in (BODY, SECRET, "Storage plan"):
        assert text not in dump + lab.log
    for role in ("owner", "agent-a", "agent-b"):
        token = lab.role(role, "/usr/bin/cat", str(lab.credential(role))).stdout.strip()
        assert token.startswith("hearth_") and "synthetic" not in token
        assert token not in dump + lab.log + arguments


def test_the_system_refuses_agents_everything_but_their_own(lab: Separated) -> None:
    for role in ("agent-a", "agent-b"):
        lab.agent(role)
    app, runtime, data = lab.root / "app", lab.root / "runtime", lab.root / "data"
    core, wrapper = lab.core_pid, lab.wrapper
    assert wrapper is not None
    # Everything refused to an agent, by who can do it. The same attempts then
    # succeed for that user, so the uid stopped the agents, not a faulty probe.
    # Python itself belongs to the host's root, so its replacement has no control.
    for_core: list[tuple[str, Any]] = [
        *on_process(core), ("read", lab.db), ("write", lab.db), ("list", data),
        ("create", data / "x"), ("read", data / "core.lock"), ("read", runtime / "core.lock"),
        ("list", runtime / "owner"), ("bind", runtime / "agent" / "new.sock"),
        ("rename", lab.agent_socket), ("rename", runtime / "agent"),
        ("chmod", lab.agent_socket), ("unlink", lab.agent_socket),
    ]  # fmt: skip
    for_supervisor: list[tuple[str, Any]] = [
        ("read", lab.root / "isolation.json"), ("rename", runtime), ("rename", app),
        ("rename", app / "bin" / "hearth-mcp"), ("write", app / "bin" / "hearth-core"),
        ("create", app / "lib" / "json.py"), ("write", app / "lib" / "hearth" / "core.py"),
        ("unlink", app / "bin" / "hearth-core"),
    ]  # fmt: skip
    for_owner: list[tuple[str, Any]] = [
        ("read", lab.credential("owner")), ("list", lab.owner_dir), ("connect", lab.owner_socket),
    ]  # fmt: skip

    def own(role: str) -> list[tuple[str, Any]]:
        return [("read", lab.credential(role)), ("list", lab.credential(role).parent)]

    for role, other in (("agent-a", "agent-b"), ("agent-b", "agent-a")):
        attempts = [
            *for_core, *for_supervisor, *for_owner, *own(other), ("write", PYTHON),
            ("terminate", core), ("terminate", wrapper.pid),
        ]  # fmt: skip
        answers = lab.probe_inside(role, core, *attempts)
        wrong = [
            (attempt, answer)
            for attempt, answer in zip(attempts, answers, strict=True)
            if not refusals([answer])
        ]
        assert wrong == []
        # Files also as an agent really runs, in its own namespaces.
        files = [*for_core[5:], *for_supervisor, *for_owner, *own(other)]
        assert refusals(lab.probe(role, *files))
        assert lab.probe(role, ("terminate", core)) == ["ESRCH"]  # it cannot even name it
        allowed = [*own(role), ("connect", lab.agent_socket), ("read", app / "bin/hearth-core")]
        assert lab.probe(role, *allowed) == ["allowed"] * 4
    assert refusals(lab.probe("owner", *for_core[5:8], ("connect", lab.agent_socket)))
    assert lab.core_pid == core and alive(core)

    assert lab.probe("owner", *for_owner) == ["allowed"] * len(for_owner)
    for role, controls in (("core", for_core), ("supervisor", for_supervisor)):
        assert lab.probe_inside(role, core, *controls) == ["allowed"] * len(controls)
    assert lab.probe_inside("core", core, ("terminate", core)) == ["allowed"]
    assert wrapper.wait(timeout=20) == 0


def test_a_credential_works_only_for_its_agent_and_uid(lab: Separated) -> None:
    ids = {role: lab.agent(role) for role in ("agent-a", "agent-b")}
    tokens = {role: lab.token(role) for role in ("owner", "agent-a", "agent-b")}
    private = lab.credential("agent-a").parent
    wrong = lab.plant("agent-a", private / "wrong", tokens["agent-a"][:-4] + "AAAA")
    swapped = lab.plant("agent-a", private / "swapped", tokens["agent-b"])
    owners = lab.plant("agent-a", private / "owners", tokens["owner"])
    copied = lab.plant("agent-a", private / "copied", tokens["agent-a"])
    by_core = lab.plant("core", lab.root / "data" / "copied", tokens["agent-a"])

    for role in ("agent-a", "agent-b"):
        assert lab.login(role, lab.credential(role)) == (0, "")
    assert lab.login("agent-a", copied) == (0, "")
    failed = [
        lab.login("agent-a", wrong), lab.login("agent-a", swapped), lab.login("agent-a", owners),
        lab.login("core", by_core),
    ]  # fmt: skip
    assert failed == [(1, "hearth-mcp: unauthenticated")] * 4  # all alike from outside

    audit = [row for row in lab.owner("audit") if row["action"] == "session.start"]
    seen = [
        (row["actor_id"], row["claimed_actor_id"], row["peer_uid"], row["reason"])
        for row in audit
        if not str(row["actor_id"]).startswith("own_")
    ]
    a, b = env.ROLE_ID["agent-a"], env.ROLE_ID["agent-b"]
    owner_id = next(row["actor_id"] for row in audit if str(row["actor_id"]).startswith("own_"))
    assert seen == [
        (ids["agent-a"], None, a, "authenticated"),
        (ids["agent-b"], None, b, "authenticated"),
        (ids["agent-a"], None, a, "authenticated"),
        (None, None, a, "credential_unknown"),
        (None, ids["agent-b"], a, "agent_uid_mismatch"),
        (None, owner_id, a, "owner_credential_on_wrong_channel"),
        (None, None, env.ROLE_ID["core"], "peer_uid_not_allowed"),
    ]
    assert not any(token in json.dumps(audit) + lab.log for token in tokens.values())
    status = lab.owner("status")
    assert status["mode"] == "separated" and status["agent_uid_required"] is True
    assert status["uid_namespace"]["uid_map"][0].startswith("0 ")


def test_registering_another_uid_ends_a_live_session(lab: Separated) -> None:
    ids = {role: lab.agent(role) for role in ("agent-a", "agent-b")}
    b_uid = str(env.ROLE_ID["agent-b"])
    elsewhere = lab.plant(
        "agent-a", lab.credential("agent-a").parent / "swapped", lab.token("agent-b")
    )

    async def run() -> None:
        async def owner(*args: str) -> None:
            await anyio.to_thread.run_sync(lambda: lab.owner(*args))

        async with lab.session("agent-a") as a, lab.session("agent-b") as b:
            ask = {"purpose": PURPOSE}
            await ok(b, "memory_list", **ask)
            # Even if the old uid is back before the agent calls again.
            await owner("agent-bind", ids["agent-b"], "--uid", "9")
            await owner("agent-bind", ids["agent-b"], "--uid", b_uid)
            gone = await refused(b, "memory_list", **ask)
            assert gone["error"]["code"] == "unauthenticated"
            await ok(b, "memory_list", **ask)  # a new handshake

            for change in (("agent-bind", ids["agent-b"], "--uid", "9"),
                           ("agent-unbind", ids["agent-b"])):  # fmt: skip
                await owner(*change)
                for _ in range(2):  # the live session, then a new handshake
                    again = await refused(b, "memory_list", **ask)
                    assert again["error"] == gone["error"]
            await ok(a, "memory_list", **ask)

    anyio.run(run)
    taken = lab.command("agent-bind", ids["agent-b"], "--uid", str(env.ROLE_ID["agent-a"]))
    assert taken.returncode == 1 and "conflict" in taken.stderr
    reasons = [
        (row["claimed_actor_id"], row["peer_uid"], row["reason"])
        for row in lab.owner("audit")
        if row["result"] == "denied" and row["actor_id"] is None
    ]
    expected = ["agent_uid_registered_anew", *["agent_uid_mismatch"] * 2]
    expected += ["agent_uid_not_registered"] * 2
    assert reasons == [(ids["agent-b"], int(b_uid), reason) for reason in expected]

    # The registration decides, and nothing else about the uid does.
    lab.owner("agent-unbind", ids["agent-a"])
    lab.owner("agent-bind", ids["agent-b"], "--uid", str(env.ROLE_ID["agent-a"]))
    assert lab.login("agent-a", elsewhere) == (0, "")
    assert lab.login("agent-a", lab.credential("agent-a"))[0] == 1
    assert lab.login("agent-b", lab.credential("agent-b"))[0] == 1


def test_agents_cannot_use_or_inspect_each_other(lab: Separated) -> None:
    for role in ("agent-a", "agent-b"):
        lab.agent(role)
    for role, other in (("agent-a", "agent-b"), ("agent-b", "agent-a")):
        # The reason matters: a file that is not there would also stop the bridge.
        assert lab.login(role, lab.credential(other)) == (
            2, "hearth-mcp: credential file cannot be read: Permission denied",
        )  # fmt: skip
        absent = lab.login(role, lab.credential(role).with_name("absent"))
        assert absent[0] == 2 and "No such file" in absent[1]
        # Even with a credential it can read, the owner's socket is out of reach.
        done = lab.role(
            role, lab.program("hearth-owner"), "--socket", lab.owner_socket,
            "--credential-file", str(lab.credential(role)), "grants",
        )  # fmt: skip
        assert done.returncode == 1 and "unavailable" in done.stderr
    # The attempts ended at the system, before the core: only the owner is on record.
    assert {str(row["actor_id"])[:4] for row in lab.owner("audit")} == {"own_"}

    outer = json.loads(lab.isolation("show-env", "--root", str(lab.root), "--role", "core").stdout)
    assert CANARY not in json.dumps(outer)
    seen = lab.role("agent-a", PYTHON, "-I", "-c", "import os; print(sorted(os.environ))").stdout
    assert "HEARTH_AGENT_SOCKET" in seen and CANARY not in seen and "HOME" not in seen

    async def inspect() -> None:
        async with lab.session("agent-b") as b:
            uid = env.preflight()["subuid"]["start"] + env.ROLE_ID["agent-b"] - 1
            bridges = [
                int(entry.name)
                for entry in Path("/proc").iterdir()
                if entry.name.isdigit() and _runs_in(entry, uid, lab.root)
            ]
            assert len(bridges) == 1
            attempts = on_process(bridges[0])

            def probe(role: str, *more: tuple[str, Any]) -> list[str]:
                return lab.probe_inside(role, bridges[0], *attempts, *more)

            stop = ("terminate", bridges[0])
            assert refusals(await anyio.to_thread.run_sync(probe, "agent-a", stop))
            assert await anyio.to_thread.run_sync(probe, "agent-b") == ["allowed"] * 5
            assert (await ok(b, "memory_list", purpose=PURPOSE))["total"] == 0

    anyio.run(inspect)


def _runs_in(entry: Path, uid: int, root: Path) -> bool:
    try:
        return entry.stat().st_uid == uid and str(root) in (entry / "cmdline").read_text()
    except OSError:
        return False


def test_files_cross_users_as_descriptors(lab: Separated) -> None:
    """The core cannot reach the owner's directory by path, only by descriptor."""
    notes, bundle = lab.owner_dir / "notes", lab.owner_dir / "export.zip"
    script = (
        "import os, pathlib, sys\n"
        "os.umask(0o022)\n"
        "notes = pathlib.Path(sys.argv[1]); notes.mkdir()\n"
        "(notes / 'a.md').write_text('# Note\\nSynthetic text', 'utf-8')\n"
        "(notes / 'closed.md').write_text('# Private\\nText', 'utf-8')\n"
        "(notes / 'closed.md').chmod(0o600)\n"
    )
    assert lab.role("owner", PYTHON, "-I", "-c", script, str(notes)).returncode == 0
    assert lab.probe("core", ("list", notes), ("read", notes / "a.md")) == ["EACCES"] * 2

    lab.owner("source-authorize", "notes", str(notes), "--scope", SCOPE)
    report = lab.owner("import-markdown", "notes")
    assert report["created"] == 1
    # A directory descriptor does not lift the permissions of the files in it.
    assert [item["source_uri"] for item in report["issues"]] == ["closed.md"]
    assert [row["title"] for row in lab.owner("memory-search")] == ["Note"]

    lab.owner("export", str(bundle))
    assert lab.probe("owner", ("read", bundle)) == ["allowed"]
    for role in ("core", "agent-a", "agent-b"):
        assert lab.probe(role, ("read", bundle)) == ["EACCES"]
    again = lab.owner("import", str(bundle))
    assert [row["title"] for row in lab.owner("memory-search")] == ["Note"], again


def test_launcher_reports_and_never_orphans_the_core(lab: Separated) -> None:
    second = lab.spawn()
    text = second.communicate(timeout=20)[1]
    assert second.returncode == 1 and "another core" in text and "exited early" in text

    # In the namespace the host's root is anonymous, so it must be named.
    done = lab.role(
        "core", lab.program("hearth-core"), "migrate", "--data-dir", str(lab.root / "data")
    )
    assert done.returncode == 1 and "can be changed by others" in done.stderr

    # A credential is moved once, only from the owner's private files.
    lab.agent("agent-a")
    for name in ("credential", "missing", "../agents/agent-a/credential"):
        done = lab.isolation(
            "hand-over", "--root", str(lab.root), "--name", name, "--agent", "agent-a"
        )
        assert done.returncode == 1, name
    assert lab.owner("grants") == []  # the owner's credential is still in place
    assert lab.isolation("bootstrap", "--root", str(lab.root)).returncode == 1
    assert lab.owner("grants") == []  # and so is the database

    core, wrapper = lab.core_pid, lab.wrapper
    assert wrapper is not None
    wrapper.kill()
    wrapper.communicate(timeout=20)
    wait_until(lambda: not alive(core))
    late = lab.spawn("--ready-timeout", "0.001")
    text = late.communicate(timeout=20)[1]
    assert late.returncode == 1 and "not ready in time" in text
    lab.start()  # nothing left behind holds the lock
    lab.stop()
