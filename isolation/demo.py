"""One command for the whole local demo: ``start``, ``stop``, ``status``, ``login-code``, and
``connect``, ``client-config`` and ``disconnect`` for a client of your own.

``start`` leaves one supervisor process behind, which runs the core, the web gateway,
Ember and the model server as separate users. It holds a lock while it lives, and every
process below it is killed by the kernel when it dies, however it dies. All data is
synthetic and stays between runs. Nothing is ever downloaded here.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import http.client
import json
import os
import secrets
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
from mcp import Client, StdioServerParameters
from mcp_types import TextContent

from hearth import client_config, mcp_server
from hearth.adapters import portable
from hearth.contracts import SNAPSHOT_FORMAT_VERSION, PortableSnapshot
from hearth.ember import PROVIDER, PURPOSE, setup
from hearth.web.owner import EMBER_NAME

from . import demo_data as data
from . import environment as env
from . import real_core

REPO = Path(__file__).resolve().parents[1]
SHARE = Path.home() / ".local" / "share"
DEFAULT_HOME = SHARE / "hearth-demo"
DEFAULT_MODEL = SHARE / "hearth-ember" / "model"
PORT = 8790
READY_SECONDS = 30.0
MODEL_SECONDS = 240.0  # the weights may have to come from a slow disk
STOP_SECONDS = 20.0
ORDER = ("core", "inference", "ember", "gateway")
NEEDED = ("core", "gateway")  # without these there is nothing to show
OUTSIDE = ("agent-a", "agent-b")  # the identities that the layout has for clients


class DemoError(Exception):
    """Shown to the user as it is."""


class Stopped(Exception):
    """A stop request arrived while starting."""


@dataclass(frozen=True)
class Place:
    """Where the demo keeps its things, outside the repository."""

    home: Path

    @property
    def site(self) -> Path:
        return self.home / "site"  # the isolation layout, with database and credentials

    @property
    def seeded(self) -> Path:
        return self.home / "seeded"

    @property
    def state(self) -> Path:
        return self.home / "run.json"

    @property
    def lock(self) -> Path:
        return self.home / "supervisor.lock"

    def log(self, name: str) -> Path:
        return self.home / "logs" / f"{name}.log"


# -- commands --------------------------------------------------------------------------


def start(place: Place, web: Path, model: Path, port: int) -> int:
    _prepare_home(place)
    if not (web / "index.html").is_file():
        raise DemoError(f"{web} has no index.html; name the front end's files with --web-dir")
    if _is_locked(place):
        raise DemoError("the demo is already running; see status, or stop it first")
    _nothing_runs(place)
    _port_is_free(port)
    reader, writer = os.pipe()
    with open(place.log("supervisor"), "wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "isolation.demo", "--home", str(place.home), "supervise",
             "--web-dir", str(web), "--model-dir", str(model), "--port", str(port),
             "--report", str(writer)],
            cwd=REPO, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            pass_fds=(writer,), start_new_session=True,
        )  # fmt: skip
    os.close(writer)
    try:
        with os.fdopen(reader, encoding="utf-8") as lines:
            for line in lines:
                message = json.loads(line)
                if "failed" in message:
                    process.wait()
                    raise DemoError(f"{message['failed']}\nNothing was left running.")
                if "ready" in message:
                    break
                print(message["step"], flush=True)
            else:
                process.wait()
                raise DemoError(f"the supervisor ended early; see {place.log('supervisor')}")
    except KeyboardInterrupt:
        process.send_signal(signal.SIGTERM)
        process.wait()
        raise DemoError("stopped before it was ready") from None
    print()
    _show_status(place, _read_state(place))
    print()
    return login_code(place)


def login_code(place: Place) -> int:
    """A new code for a new browser tab. Open sessions go on."""
    state = _running(place)
    directory = env._load_manifest(place.site)["gateway_state_dir"]
    done = _role(place, "owner", "hearth-web", "login-code", "--state-dir", directory)
    if done.returncode != 0:
        raise DemoError(f"no sign-in code could be made: {done.stderr.strip()}")
    print(f"Open          {state['url']}")
    print(f"Sign-in code  {done.stdout.strip()}   (works once, for 10 minutes)")
    return 0


def stop(place: Place) -> int:
    if not place.home.exists() or not _is_locked(place):
        print("The demo is not running.")
        return 0
    with contextlib.suppress(ProcessLookupError):
        # Unlike a pid, this cannot come to mean another process.
        supervisor = os.pidfd_open(int(_running(place)["pid"]))
        try:
            signal.pidfd_send_signal(supervisor, signal.SIGTERM)
            if not select.select([supervisor], [], [], STOP_SECONDS * len(ORDER))[0]:
                # The kernel then ends everything below it.
                signal.pidfd_send_signal(supervisor, signal.SIGKILL)
                select.select([supervisor], [], [], 5)
        finally:
            os.close(supervisor)
    _nothing_runs(place)
    place.state.unlink(missing_ok=True)
    print("Stopped. No process is left. The data stays for the next start.")
    return 0


def status(place: Place, as_json: bool) -> int:
    """0: everything works. 1: something does not. 3: not running."""
    if not place.home.exists() or not _is_locked(place):
        print(json.dumps({"running": False}) if as_json else "The demo is not running.")
        return 3
    state = _read_state(place)
    if state.get("phase") == "running":
        state["checks"] = _checks(place, state)
    if as_json:
        print(json.dumps({"running": True, **state}, indent=2))
    else:
        _show_status(place, state)
    return 0 if state.get("checks") and all(v == "ok" for v in state["checks"].values()) else 1


def reset(place: Place, sure: bool) -> int:
    if not sure:
        raise DemoError(f"this deletes all demo data in {place.home}; add --yes to do it")
    if not place.home.exists():
        print("There is no demo data.")
        return 0
    try:
        with _locked(place):
            _remove_site(place)
    except BlockingIOError:
        raise DemoError("the demo is running; stop it first") from None
    print("The demo data is deleted. The next start makes it anew.")
    return 0


# -- clients of your own ---------------------------------------------------------------


@dataclass(frozen=True)
class Wish:
    """What the owner says about a new agent."""

    name: str
    provider: str
    purpose: str
    scopes: tuple[str, ...]
    may_request: bool


def connect(place: Place, wish: Wish) -> int:
    """Register an agent and give it one of the identities. It has access to nothing."""
    _running(place)
    if not client_config.NAME.fullmatch(wish.name):
        raise DemoError("a name has up to 64 letters, digits, - and _")
    agents = _owner(place, "agents")
    if any(row["name"] == wish.name for row in agents):
        raise DemoError(
            f"the name {wish.name} is taken, or was used before; the record of what an agent did"
            " stays under its name"
        )
    held = {row["uid"]: row["name"] for row in agents if row["status"] == "active"}
    free = [role for role in OUTSIDE if env.ROLE_ID[role] not in held]
    if not free:
        names = " and ".join(held[env.ROLE_ID[role]] for role in OUTSIDE)
        raise DemoError(
            f"this demo has room for two clients, and {names} have it. To end the access of one"
            f" for good and make room: hearth-demo disconnect <name>"
        )
    role, handoff = free[0], f"{secrets.token_hex(8)}.handoff"
    _owner(place, "purpose-add", wish.purpose)
    if wish.provider != "none":
        _owner(place, "provider-add", wish.provider)
    # What is left there belonged to an agent that was disabled.
    real_core.take_back(place.site, role)
    added = _owner(
        place, "agent-add", "--name", wish.name, "--provider", wish.provider, "--purpose",
        wish.purpose, "--uid", str(env.ROLE_ID[role]),
        *(part for scope in wish.scopes for part in ("--propose-scope", scope)),
        *(["--may-request-access"] if wish.may_request else []),
        "--credential-out", str(place.site / "owner" / handoff),
    )  # fmt: skip
    try:
        real_core.hand_over(place.site, handoff, role)
    except BaseException:
        _owner(place, "agent-disable", added["agent_id"])
        raise
    print(f"{wish.name} is registered as {added['agent_id']}. It can read nothing yet.")
    print(f"Its declared recipient is {wish.provider}: declared by you, not checked.")
    print(f"Next: hearth-demo client-config {wish.name} --client ...")
    return 0


def disconnect(place: Place, name: str) -> int:
    """End an agent for good and make room for another."""
    _running(place)
    row = _agent(place, name)
    _owner(place, "agent-disable", row["agent_id"])
    real_core.take_back(place.site, _identity(row))
    print(f"{name} has no access any more, and its credential is deleted. What it already read")
    print("stays wherever it went. Now remove Hearth from the client's own configuration.")
    return 0


def show_client_config(place: Place, name: str, client: str) -> int:
    _running(place)
    _identity(_agent(place, name))
    command = [str(REPO / "hearth-demo"), "--home", str(place.home), "mcp", name]
    python = os.environ.get("HEARTH_PYTHON")
    try:
        client_config.show(client, "hearth", command, {"HEARTH_PYTHON": python} if python else {})
    except ValueError as error:
        raise DemoError(str(error)) from None
    return 0


def serve_client(place: Place, name: str) -> int:
    """What a client starts: ``hearth-mcp`` as the agent's own user, until one of the client,
    the demo and the server ends."""
    try:
        supervisor = os.pidfd_open(int(_running(place)["pid"]))
        role = _identity(_agent(place, name))
    except (DemoError, env.IsolationError, OSError, subprocess.TimeoutExpired) as error:
        told = isinstance(error, DemoError)
        return mcp_server.refuse_start(1, str(error) if told else "the demo does not answer")
    process = subprocess.Popen(_role_command(place, role, "hearth-mcp"), cwd=REPO)
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_: process.terminate())
    child = os.pidfd_open(process.pid)
    if child not in select.select([child, supervisor], [], [])[0]:
        process.terminate()  # nothing may keep the layout in use after a stop
    return process.wait()


def as_owner(place: Place, arguments: list[str]) -> int:
    """The owner's own command, with this terminal."""
    _running(place)
    return subprocess.run(
        _role_command(place, "owner", "hearth-owner", *arguments), cwd=REPO, check=False
    ).returncode


def _owner(place: Place, *arguments: str) -> Any:
    done = _role(place, "owner", "hearth-owner", *arguments)
    if done.returncode != 0:
        raise DemoError(f"{arguments[0]} was refused: {done.stderr.strip()[:300]}")
    return json.loads(done.stdout) if done.stdout.strip() else None


def _agent(place: Place, name: str) -> dict[str, Any]:
    for row in _owner(place, "agents"):
        if row["name"] == name and row["status"] == "active":
            return dict(row)
    raise DemoError("no active agent has this name; see hearth-demo connect")


def _identity(row: dict[str, Any]) -> str:
    for role in OUTSIDE:
        if env.ROLE_ID[role] == row["uid"]:
            return role
    raise DemoError("this agent has none of the identities for clients")


def _checks(place: Place, state: dict[str, Any]) -> dict[str, str]:
    """Ask each service itself, as the user who is allowed to."""
    found = {}
    core = _role(place, "owner", "hearth-owner", "status")
    found["core"] = "ok" if core.returncode == 0 else "unavailable"
    found["gateway"] = "ok" if _gateway_answers(state["port"]) else "unavailable"
    services = state["services"]
    if services.get("ember", {}).get("state") != "ready":
        found["ember"] = found["model"] = "unavailable"
    else:
        manifest = env._load_manifest(place.site)
        health = _role(
            place, "owner", "hearth-ember", "health", "--socket", manifest["ember_socket"],
            "--ember-uid", str(manifest["roles"]["ember"]["uid"]),
        )  # fmt: skip
        try:
            answer = json.loads(health.stdout)
            found["ember"], found["model"] = "ok", str(answer["model"]["state"])
        except (ValueError, KeyError, TypeError):
            found["ember"] = found["model"] = "unavailable"
    if services.get("inference", {}).get("state") == "missing":
        found["model"] = "missing"
    return found


def _show_status(place: Place, state: dict[str, Any]) -> None:
    checks = state.get("checks") or {}
    print(f"Hearth demo, synthetic data only: {state.get('phase', 'starting')}")
    for name in ORDER:
        service = state.get("services", {}).get(name, {"state": "not started"})
        answer = checks.get("model" if name == "inference" else name)
        note = f"  {service['note']}" if service.get("note") else ""
        print(f"  {name:<10} {answer or service['state']}{note}")
    print(f"  logs       {place.home / 'logs'}")


# -- the supervisor --------------------------------------------------------------------


@dataclass
class Service:
    name: str
    process: subprocess.Popen[bytes]
    ready: bytes
    limit: float


@dataclass
class Supervisor:
    place: Place
    web: Path
    model: Path
    port: int
    report: int
    stopping: bool = False
    running: list[Service] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)

    def run(self) -> int:
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(number, self._stop)
        try:
            with _locked(self.place, wait=10):
                return self._run_locked()
        except BlockingIOError:
            self._tell(failed="another start is in progress")
            return 1

    def _run_locked(self) -> int:
        self.state = {
            "phase": "starting", "pid": os.getpid(), "port": self.port,
            "url": f"http://127.0.0.1:{self.port}", "services": {},
        }  # fmt: skip
        self._save()
        reason: str | None = None
        try:
            self._start()
            self.state["phase"] = "running"
            self._save()
            self._tell(ready=True)
            os.close(self.report)
            reason = self._watch()
        except Stopped:
            reason = None
        except (DemoError, env.IsolationError, OSError, subprocess.SubprocessError) as error:
            reason = str(error) or type(error).__name__
        finally:
            self._end_all()
            self.place.state.unlink(missing_ok=True)
        if reason:
            print(f"hearth-demo: {reason}", file=sys.stderr, flush=True)
            with contextlib.suppress(OSError):
                self._tell(failed=reason)
        return 1 if reason else 0

    def _start(self) -> None:
        place = self.place
        if not place.seeded.exists():
            if place.site.exists():  # an earlier first start did not get to its end
                _remove_site(place)
            self._tell(step="Making the separate users' directories and the database ...")
            env.prepare_userns(place.site)
            real_core.bootstrap(place.site)
        self._tell(step="Installing the present program and front end ...")
        real_core.refresh(place.site, self.web)
        self.manifest = env._load_manifest(place.site)

        self._tell(step="Starting the core ...")
        self._launch("core", "serve", "--root", str(place.site), ready=b"hearth-core: ready")
        self._await("core")
        if not place.seeded.exists():
            self._tell(step="Writing the synthetic sample data, once ...")
            seed(place)
            _write(place.seeded, datetime.now(UTC).isoformat() + "\n")

        missing = self._start_model()
        self._start_ember()
        self._tell(step="Starting the web gateway ...")
        roles, manifest = self.manifest["roles"], self.manifest
        extra = ["--model-missing"] if missing else []
        self._launch_role(
            "gateway", "owner", "hearth-web", "serve", "--state-dir", manifest["gateway_state_dir"],
            "--web-dir", str(place.site / "app" / "web"), "--port", str(self.port),
            "--ember-socket", manifest["ember_socket"], "--ember-uid", str(roles["ember"]["uid"]),
            *extra, ready=b"hearth-web: ready",
        )  # fmt: skip
        self._await("gateway")
        if not _gateway_answers(self.port):
            raise DemoError("the gateway does not answer on its port")
        for name in ("ember", "inference"):
            if name in [service.name for service in self.running]:
                if name == "inference":
                    self._tell(step="Waiting for the local model to load ...")
                self._await(name)

    def _start_model(self) -> bool:
        """Whether no model is installed. That is said, never repaired by a download."""
        problem = model_problem(self.model)
        if problem is not None:
            self._note("inference", "missing", problem)
            self._tell(step=f"No local model, so Ember cannot answer. {problem}")
            return True
        self._tell(step="Starting the local model server ...")
        self._launch_role(
            "inference", "inference", "hearth-inference", "serve", "--model-dir", str(self.model),
            "--socket", self.manifest["inference_socket"], "--shared",
            ready=b"hearth-inference: ready", limit=MODEL_SECONDS,
        )  # fmt: skip
        return False

    def _start_ember(self) -> None:
        roles = self.manifest["roles"]
        self._tell(step="Starting Ember ...")
        self._launch_role(
            "ember", "ember", "hearth-ember", "serve", "--socket", self.manifest["ember_socket"],
            "--shared", "--gateway-uid", str(roles["owner"]["uid"]),
            "--inference-socket", self.manifest["inference_socket"],
            "--inference-uid", str(roles["inference"]["uid"]),
            "--state-dir", self.manifest["ember_state_dir"], ready=b"hearth-ember: ready",
        )  # fmt: skip

    def _launch_role(
        self, name: str, role: str, program: str, *arguments: str, ready: bytes,
        limit: float = READY_SECONDS,
    ) -> None:  # fmt: skip
        self._launch(
            name, "run-role", "--root", str(self.place.site), "--role", role,
            command=[real_core.program(self.place.site, program), *arguments],
            ready=ready, limit=limit,
        )  # fmt: skip

    def _launch(
        self, name: str, action: str, *options: str, command: list[str] | None = None,
        ready: bytes, limit: float = READY_SECONDS,
    ) -> None:  # fmt: skip
        self._check_stop()
        line = [sys.executable, "-m", "isolation", action, *options, "--parent", str(os.getpid())]
        if command:
            line += ["--", *command]
        with open(self.place.log(name), "wb") as log:
            process = subprocess.Popen(
                line, cwd=REPO, stdin=subprocess.DEVNULL, stdout=log, stderr=log
            )
        self.running.append(Service(name, process, ready, limit))
        self._note(name, "starting")

    def _await(self, name: str) -> None:
        """Until its ready line. Ember and the model may fail, and the rest goes on."""
        service = next(item for item in self.running if item.name == name)
        deadline = time.monotonic() + service.limit
        while service.ready not in self.place.log(name).read_bytes().splitlines():
            self._check_stop()
            late = time.monotonic() > deadline
            if service.process.poll() is None and not late:
                time.sleep(0.05)
                continue
            problem = "was not ready in time" if late else "ended early"
            self._end(service)
            text = f"{name} {problem}: {self._last_line(name)}"
            if name in NEEDED:
                raise DemoError(text)
            self._note(name, "failed", text)
            self._tell(step=f"{text}. The rest goes on.")
            return
        self._note(name, "ready")

    def _watch(self) -> str | None:
        while True:
            for service in list(self.running):
                if service.process.poll() is None:
                    continue
                self.running.remove(service)
                text = f"{service.name} ended: {self._last_line(service.name)}"
                if service.name in NEEDED:
                    return None if self.stopping else text
                self._note(service.name, "failed", text)
            if self.stopping:
                return None
            time.sleep(0.2)

    def _end_all(self) -> None:
        for service in reversed(list(self.running)):
            self._end(service)

    def _end(self, service: Service) -> None:
        if service in self.running:
            self.running.remove(service)
        if service.process.poll() is None:
            service.process.terminate()
            try:
                service.process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                service.process.kill()
        service.process.wait()

    def _last_line(self, name: str) -> str:
        lines = self.place.log(name).read_text("utf-8", "replace").splitlines()
        return lines[-1][:300] if lines else "no message"

    def _note(self, name: str, state: str, note: str = "") -> None:
        self.state["services"][name] = {"state": state, "note": note}
        self._save()

    def _save(self) -> None:
        _write(self.place.state, json.dumps(self.state) + "\n")

    def _tell(self, **message: object) -> None:
        os.write(self.report, (json.dumps(message, ensure_ascii=False) + "\n").encode())

    def _stop(self, *_: object) -> None:
        self.stopping = True

    def _check_stop(self) -> None:
        if self.stopping:
            raise Stopped


def model_problem(directory: Path) -> str | None:
    """Why there is no model to run, with the command that installs it."""
    try:
        setup.installed(directory)
        env.check_root_ancestors(directory / "bin")
    except (setup.SetupError, env.IsolationError) as error:
        command = Path(sys.executable).parent / "hearth-ember"
        return f"{error}. To install it: {command} setup --model-dir {directory}"
    return None


# -- the sample data -------------------------------------------------------------------


def seed(place: Place) -> None:
    """Through the owner's command and an agent's MCP server, as anybody else would."""

    def owner(*arguments: str, text: str = "", file: Path | None = None) -> Any:
        done = _role(place, "owner", "hearth-owner", *arguments, text=text, file=file)
        if done.returncode != 0:
            raise DemoError(f"the sample data could not be written: {done.stderr.strip()}")
        return json.loads(done.stdout) if done.stdout.strip() else None

    def agent(name: str, role: str, provider: str, *extra: str) -> str:
        handoff = f"{role}.handoff"
        added = owner(
            "agent-add", "--name", name, "--provider", provider,
            "--uid", str(env.ROLE_ID[role]), *extra,
            "--credential-out", str(place.site / "owner" / handoff),
        )  # fmt: skip
        real_core.hand_over(place.site, handoff, role)
        return str(added["agent_id"])

    for purpose in (PURPOSE, data.AGENT_PURPOSE):
        owner("purpose-add", purpose)
    for provider in (PROVIDER, data.AGENT_PROVIDER):
        owner("provider-add", provider)
    agent(EMBER_NAME, "ember", PROVIDER)
    writer = agent(
        data.AGENT, "agent-a", data.AGENT_PROVIDER, "--purpose", data.AGENT_PURPOSE,
        "--may-request-access",
    )  # fmt: skip
    made = {}
    for scope, kind, title, body, when in data.OWNED:
        made[title] = owner(
            "memory-add", "--scope", scope, "--kind", kind, "--title", title, "--body-file", "-",
            "--evidence", data.NOTICE, "--occurred-at", when, text=body,
        )["memory_id"]  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="hearth-demo-") as folder:
        bundle = Path(folder) / "claims"
        portable.write_bundle(_claims(writer), bundle)
        bundle.chmod(0o644)  # the owner of the demo is another user; it is a made-up sample
        owner("import", "/dev/stdin", file=bundle)
    anyio.run(_agent_asks, place, made[data.REQUESTED])


def _claims(writer: str) -> PortableSnapshot:
    """What an agent wrote earlier, as the export of another Hearth would hold it."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    memories = [f"mem_{secrets.token_hex(16)}" for _ in data.CLAIMED]
    tables: dict[str, list[dict[str, object]]] = {
        "agents": [{"agent_id": writer, "name": data.AGENT, "created_at": now}],
        "memories": [
            {"memory_id": item, "scope": data.SCOPE, "current_version": 1, "created_at": now}
            for item in memories
        ],
        "memory_versions": [
            {
                "memory_id": item, "version": 1, "kind": kind, "title": title, "body": body,
                "evidence": data.NOTICE, "occurred_at": None, "author_kind": "agent",
                "author_id": writer, "asserted_status": status, "superseded_by": None,
                "created_at": now,
            }
            for item, (kind, title, body, status) in zip(memories, data.CLAIMED, strict=True)
        ],
        "sources": [], "source_revisions": [], "grants": [], "tombstones": [],
    }  # fmt: skip
    return PortableSnapshot(SNAPSHOT_FORMAT_VERSION, now, tables)


async def _agent_asks(place: Place, wanted: str) -> None:
    line = _role_command(place, "agent-a", "hearth-mcp")
    server = StdioServerParameters(command=line[0], args=line[1:], cwd=REPO)
    wish = {"memory_id": wanted, "version": 1, "fields": ["title", "body"]}
    async with Client(server) as client:
        result = await client.call_tool("access_request", wish)
        if result.is_error:
            text = [item.text for item in result.content if isinstance(item, TextContent)]
            raise DemoError(f"the sample agent was refused: {' '.join(text)[:200]}")


# -- shared ----------------------------------------------------------------------------


def _role_command(place: Place, role: str, program: str, *arguments: str) -> list[str]:
    return [
        sys.executable, "-m", "isolation", "run-role", "--root", str(place.site), "--role", role,
        "--parent", str(os.getpid()), "--", real_core.program(place.site, program), *arguments,
    ]  # fmt: skip


def _role(
    place: Place, role: str, program: str, *arguments: str, text: str = "",
    file: Path | None = None,
) -> subprocess.CompletedProcess[str]:  # fmt: skip
    command = _role_command(place, role, program, *arguments)
    options: dict[str, Any] = {"cwd": REPO, "capture_output": True, "text": True, "timeout": 60}
    if file is None:
        return subprocess.run(command, input=text, check=False, **options)
    with open(file, "rb") as given:
        return subprocess.run(command, stdin=given, check=False, **options)


def _gateway_answers(port: int) -> bool:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/api/v1/session")
        answer = json.loads(connection.getresponse().read())
        return answer.get("authenticated") is False and answer.get("dev_fixture") is False
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _port_is_free(port: int) -> None:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as error:
            raise DemoError(f"port {port} of 127.0.0.1 cannot be used: {error.strerror}") from None


def _prepare_home(place: Place) -> None:
    home = place.home
    if home.is_relative_to(REPO):
        raise DemoError("the demo's data must be kept outside the repository")
    if not home.exists():
        home.mkdir(mode=0o711, parents=True)
        home.chmod(0o711)
        place.log("x").parent.mkdir(mode=0o700)
    elif home.stat().st_uid != os.getuid() or not place.log("x").parent.is_dir():
        raise DemoError(f"{home} is not a directory of this demo")
    env.check_root_ancestors(place.site)


def _remove_site(place: Place) -> None:
    place.seeded.unlink(missing_ok=True)
    env.destroy(place.site)


@contextlib.contextmanager
def _locked(place: Place, wait: float = 0) -> Iterator[None]:
    """Held by the supervisor for as long as it lives. Raises BlockingIOError."""
    fd = os.open(place.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    deadline = time.monotonic() + wait
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def _is_locked(place: Place) -> bool:
    try:
        with _locked(place):
            return False
    except BlockingIOError:
        return True


def _nothing_runs(place: Place) -> None:
    """Every process of a role holds the layout's lock, so this finds any that is left."""
    if (place.site / "isolation.json").exists():
        with env.layout_lock(place.site, exclusive=True):
            pass


def _read_state(place: Place) -> dict[str, Any]:
    try:
        state = json.loads(place.state.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _running(place: Place) -> dict[str, Any]:
    if not place.home.exists() or not _is_locked(place):
        raise DemoError("the demo is not running")
    if not _until(lambda: "pid" in _read_state(place), 5):
        raise DemoError(f"the supervisor holds its lock but left no state in {place.state}")
    return _read_state(place)


def _until(condition: Callable[[], bool], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _write(path: Path, text: str) -> None:
    partial = path.with_name(f".{path.name}")
    partial.write_text(text, "utf-8")
    partial.chmod(0o600)
    partial.replace(path)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hearth-demo", description=__doc__)
    parser.add_argument("--home", type=_path, default=DEFAULT_HOME, help="where the data stays")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("start", "start everything in the background and print a sign-in code"),
        ("supervise", argparse.SUPPRESS),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--web-dir", type=_path, default=REPO / "web")
        sub.add_argument("--model-dir", type=_path, default=DEFAULT_MODEL)
        sub.add_argument("--port", type=int, default=PORT)
        if name == "supervise":
            sub.add_argument("--report", type=int, required=True)
    commands.add_parser("stop", help="stop everything; the data stays")
    sub = commands.add_parser("status", help="ask every service; exits with 0 if all work")
    sub.add_argument("--json", action="store_true")
    commands.add_parser("login-code", help="print a code for a new browser tab")
    sub = commands.add_parser("reset", help="delete the demo data")
    sub.add_argument("--yes", action="store_true")
    sub = commands.add_parser("connect", help="register a client of your own, without any access")
    sub.add_argument("name")
    sub.add_argument(
        "--provider", required=True, help="who receives what it reads: provider:<name>, or none"
    )
    sub.add_argument("--purpose", required=True, help="what it reads for, as grants will say")
    sub.add_argument("--propose-scope", action="append", default=[], help="where it may propose")
    sub.add_argument("--may-request-access", action="store_true", help="let it ask you for access")
    sub = commands.add_parser("disconnect", help="end a client's access for good")
    sub.add_argument("name")
    sub = commands.add_parser("client-config", help="print what a client needs to start Hearth")
    sub.add_argument("name")
    sub.add_argument("--client", choices=client_config.CLIENTS, required=True)
    sub = commands.add_parser("mcp", help="the MCP server of one client, which starts this itself")
    sub.add_argument("name")
    sub = commands.add_parser("owner", help="your own command, hearth-owner, in this demo")
    sub.add_argument("arguments", nargs=argparse.REMAINDER)
    return parser


def _path(value: str) -> Path:
    return Path(os.path.abspath(Path(value).expanduser()))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    place = Place(args.home)
    try:
        if args.command == "supervise":
            return Supervisor(place, args.web_dir, args.model_dir, args.port, args.report).run()
        if args.command == "start":
            return start(place, args.web_dir, args.model_dir, args.port)
        if args.command == "stop":
            return stop(place)
        if args.command == "status":
            return status(place, args.json)
        if args.command == "login-code":
            return login_code(place)
        if args.command == "connect":
            scopes = tuple(args.propose_scope)
            wish = Wish(args.name, args.provider, args.purpose, scopes, args.may_request_access)
            return connect(place, wish)
        if args.command == "disconnect":
            return disconnect(place, args.name)
        if args.command == "client-config":
            return show_client_config(place, args.name, args.client)
        if args.command == "mcp":
            return serve_client(place, args.name)
        if args.command == "owner":
            return as_owner(place, args.arguments)
        return reset(place, args.yes)
    except (DemoError, env.IsolationError) as error:
        print(f"hearth-demo: {error}", file=sys.stderr)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"hearth-demo: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
