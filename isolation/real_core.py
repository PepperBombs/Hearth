"""Runs the real Hearth processes in the separated layout.

The namespace supervisor (inner UID 0) stands in for a host administrator. It
installs a read-only copy of the program and moves finished credential files to
their owners. It never prints a credential or passes one through argv.
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import os
import re
import shutil
import signal
import stat
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import environment as env

PROGRAMS = {
    "hearth-core": "hearth.core_cli",
    "hearth-owner": "hearth.owner_cli",
    "hearth-mcp": "hearth.mcp_server",
    "hearth-web": "hearth.web.cli",
    "hearth-ember": "hearth.ember.cli",
    "hearth-inference": "hearth.ember.inference_cli",
}
WEB_IGNORED = ("tests", "tools", "demo")  # next to the front end, but no part of it
DEPENDENCIES = ("mcp", "jsonschema", "uvicorn")
READY_LINE = b"hearth-core: ready\n"
SOURCE = Path(__file__).resolve().parents[1] / "src" / "hearth"


def program(root: Path, name: str) -> str:
    return str(root / "app" / "bin" / name)


def core_arguments(manifest: dict[str, Any]) -> list[str]:
    """Allowed peers and socket groups are start-up configuration of the core."""
    arguments = ["--runtime-dir", manifest["runtime_dir"], "--mode", "separated"]
    for channel, members in (("owner", ["owner"]), ("agent", manifest["agent_names"])):
        arguments += [f"--{channel}-gid", str(manifest["channel_groups"][channel]["gid"])]
        for role in members:
            arguments += [f"--{channel}-uid", str(manifest["roles"][role]["uid"])]
    return arguments


def data_arguments(root: Path, manifest: dict[str, Any]) -> list[str]:
    """Inside the namespace the host's root has no name, so its directories are
    checked here, outside it."""
    arguments = ["--data-dir", manifest["data_dir"]]
    for ancestor in root.resolve().parents:
        owner = ancestor.stat().st_uid
        if owner == 0:
            arguments += ["--unmapped-ancestor", str(ancestor)]
        elif owner != os.getuid():
            raise env.IsolationError(f"{ancestor} belongs to another user")
    return arguments


def bootstrap(root_value: str | os.PathLike[str]) -> dict[str, Any]:
    """Replace the permission fixtures with a real database and owner credential.

    The core user creates both offline, under the core's lock. The credential
    file starts in the core's private directory and is then moved, not copied,
    to the owner's.
    """
    root, manifest = _separated(root_value)
    host = env.require_host()
    distributions = _runtime_distributions()
    handoff = Path(manifest["data_dir"]) / "owner.handoff"

    _in_namespace(root, lambda: _install(root, manifest, distributions), host)
    command = [
        program(root, "hearth-core"), "init",
        *data_arguments(root, manifest), "--credential-out", str(handoff),
    ]  # fmt: skip
    if env.run_role(root, "core", command, host=host) != 0:
        raise env.IsolationError("the core could not create its database")
    owner = manifest["roles"]["owner"]
    target = Path(manifest["owner_credential"])
    _in_namespace(root, lambda: _move_credential(handoff, "core", target, owner, manifest), host)
    return {"status": "bootstrapped", "root": str(root), "owner_credential": str(target)}


def hand_over(root_value: str | os.PathLike[str], name: str, agent: str) -> dict[str, Any]:
    """Move a credential the owner just had created to exactly one agent."""
    root, manifest = _separated(root_value)
    if agent not in manifest["agent_names"]:
        raise env.IsolationError(f"unknown agent role: {agent}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        raise env.IsolationError("the credential must be a file name in the owner's directory")
    source = Path(manifest["owner_dir"]) / name
    target = Path(manifest["agents"][agent]["credential"])
    owner = manifest["roles"][agent]
    _in_namespace(root, lambda: _move_credential(source, "owner", target, owner, manifest))
    return {"status": "handed over", "agent": agent, "credential": str(target)}


def take_back(root_value: str | os.PathLike[str], agent: str) -> None:
    """Remove the credential in one agent's directory, if there is one."""
    root, manifest = _separated(root_value)
    if agent not in manifest["agent_names"]:
        raise env.IsolationError(f"unknown agent role: {agent}")
    target = Path(manifest["agents"][agent]["credential"])
    _in_namespace(root, lambda: target.unlink(missing_ok=True))


def serve(root_value: str | os.PathLike[str], ready_timeout: float) -> int:
    """Run the core in the foreground and return its exit status.

    Fails if the core exits before its ready line, or is not ready in time.
    SIGTERM and SIGINT are forwarded to it.
    """
    root, manifest = _separated(root_value)
    reader, writer = os.pipe()
    ready, late = threading.Event(), threading.Event()
    watcher: list[threading.Thread] = []

    def watch(pid: int) -> None:
        deadline = time.monotonic() + ready_timeout

        def relay() -> None:
            with os.fdopen(reader, "rb") as lines:
                for line in lines:
                    if line == READY_LINE:
                        ready.set()
                    sys.stderr.buffer.write(line)
                    sys.stderr.buffer.flush()

        def expire() -> None:
            if not ready.wait(max(0.0, deadline - time.monotonic())) and watcher[0].is_alive():
                late.set()
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)

        os.close(writer)  # the child has its own copy, so the relay ends with it
        watcher.append(threading.Thread(target=relay, daemon=True))
        watcher[0].start()
        threading.Thread(target=expire, daemon=True).start()

    command = [program(root, "hearth-core"), "serve"]
    command += data_arguments(root, manifest) + core_arguments(manifest)
    status = env.run_role(root, "core", command, on_started=watch, stderr=writer)
    watcher[0].join(5)
    if late.is_set():
        print("hearth-isolation: the core was not ready in time", file=sys.stderr)
        return 1
    if not ready.is_set():
        print(f"hearth-isolation: the core exited early with status {status}", file=sys.stderr)
        return status or 1
    return status


def _separated(root_value: str | os.PathLike[str]) -> tuple[Path, dict[str, Any]]:
    root = env._normalise_root(root_value)
    manifest = env._load_manifest(root)
    if manifest["mode"] != env.USERNS_MODE:
        raise env.IsolationError("this command needs a layout with separate users")
    return root, manifest


def _in_namespace(
    root: Path, action: Callable[[], None], host: env.Host | None = None
) -> None:
    def run() -> dict[str, Any]:
        action()
        return {"done": True}

    with env.layout_lock(root):
        result, _ = env._run_in_user_namespace(env._with_root_check(run, root), host=host)
    if not result or not result.get("done"):
        raise env.IsolationError(str((result or {}).get("namespace_error", "setup failed")))


# -- program files -------------------------------------------------------------------


def _runtime_distributions() -> list[str]:
    """Hearth's installed dependencies, without development tools."""
    found: dict[str, None] = {}
    waiting = list(DEPENDENCIES)
    while waiting:
        name = waiting.pop()
        if name in found:
            continue
        try:
            requirements = importlib.metadata.requires(name) or []
        except importlib.metadata.PackageNotFoundError:
            if name in DEPENDENCIES:
                raise env.IsolationError(f"{name} is not installed") from None
            continue  # an optional dependency, or one for another platform
        found[name] = None
        for item in requirements:
            # The one extra in use is pyjwt[crypto], which mcp asks for.
            if "extra ==" not in item or "crypto" in item:
                matched = re.match(r"[A-Za-z0-9._-]+", item)
                if matched:
                    waiting.append(matched.group())
    return sorted(found)


def refresh(root_value: str | os.PathLike[str], web: Path | None = None) -> None:
    """Install the present program, and the front end's files, in a bootstrapped layout.

    The data stays. No role may be running.
    """
    root, _ = _separated(root_value)
    distributions = _runtime_distributions()

    def replace() -> None:
        fresh, old = root / "app.new", root / "app.old"
        for leftover in (fresh, old):
            shutil.rmtree(leftover, ignore_errors=True)
        _copy_program(root, fresh, distributions, web)
        if (root / "app").exists():
            (root / "app").rename(old)
        fresh.rename(root / "app")
        shutil.rmtree(old, ignore_errors=True)

    with env.layout_lock(root, exclusive=True):  # which finds a role that still runs
        pass
    _in_namespace(root, replace)


def _install(root: Path, manifest: dict[str, Any], distributions: list[str]) -> None:
    _remove_fixtures(manifest)
    _copy_program(root, root / "app", distributions, None)


def _copy_program(root: Path, app: Path, distributions: list[str], web: Path | None) -> None:
    """Make ``app``, later ``<root>/app``: readable by every role, writable by none."""
    interpreter = Path(os.path.realpath(sys.executable))
    env.check_root_ancestors(interpreter)
    if not interpreter.stat().st_mode & stat.S_IXOTH:
        raise env.IsolationError(f"{interpreter} cannot be executed by the mapped users")
    library, installed = app / "lib", str(root / "app" / "lib")
    (app / "bin").mkdir(parents=True)
    library.mkdir()
    shutil.copytree(SOURCE, library / "hearth", ignore=shutil.ignore_patterns("__pycache__"))
    for name in distributions:
        for file in importlib.metadata.files(name) or []:
            if ".." in file.parts or file.suffix == ".pyc":
                continue  # console scripts and caches
            target = library / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(file.locate()), target)
    for name, module in PROGRAMS.items():
        # -I ignores the environment and the current directory.
        (app / "bin" / name).write_text(
            f"#!{interpreter} -IB\nimport sys\nsys.path.insert(0, {installed!r})\n"
            f"from {module} import main\nsys.exit(main())\n",
            encoding="utf-8",
        )
    if web is not None:
        shutil.copytree(web, app / "web", ignore=_not_served(web))
    for directory, _, names in os.walk(app):
        os.chmod(directory, 0o755)
        for name in names:
            path = Path(directory) / name
            if path.is_symlink():  # chmod would change whatever it leads to
                raise env.IsolationError(f"{path} must not be a link")
            os.chmod(path, 0o755 if directory.endswith("/bin") else 0o644)


def _not_served(web: Path) -> Callable[[str, list[str]], set[str]]:
    """Leave out links, which could lead anywhere, and what only lies beside the pages."""

    def ignored(at: str, names: list[str]) -> set[str]:
        links = {name for name in names if (Path(at) / name).is_symlink()}
        return links | (set(WEB_IGNORED) if Path(at) == web else set())

    return ignored


def _remove_fixtures(manifest: dict[str, Any]) -> None:
    """Only the synthetic files of ``prepare`` are removed, never a real database."""
    database = Path(manifest["database"])
    if env.DB_MARKER.encode() not in database.read_bytes():
        raise env.IsolationError("the layout already holds a database that is not the fixture")
    credentials = [Path(manifest["owner_credential"])]
    credentials += [Path(agent["credential"]) for agent in manifest["agents"].values()]
    for credential in credentials:
        if "_synthetic_fixture_only" not in credential.read_text(encoding="utf-8"):
            raise env.IsolationError(f"{credential} is not the synthetic fixture")
    for path in (database, *credentials):
        path.unlink()


# -- credentials -----------------------------------------------------------------------


def _move_credential(
    source: Path, writer: str, target: Path, reader: dict[str, Any], manifest: dict[str, Any]
) -> None:
    """Give a private file to its reader and move it. The content is never read."""
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        private = stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
        if not private or info.st_nlink != 1 or info.st_uid != manifest["roles"][writer]["uid"]:
            raise env.IsolationError(f"{source} is not a private file of the {writer}")
        if os.path.lexists(target):
            raise env.IsolationError(f"{target} already exists")
        os.fchown(fd, int(reader["uid"]), int(reader["gid"]))
        os.rename(source, target)
    finally:
        os.close(fd)
