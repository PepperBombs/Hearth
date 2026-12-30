"""Unprivileged local isolation environment for Hearth 1.5 synthetic verification.

This module implements the permission layout from the Hearth 1.5 IPC contract
version 1 (see docs/ISOLATION_ENV.md), and the identities of Ember and of the local
model server. It does not implement the Hearth core or the IPC protocol. Separated
verification uses an unprivileged Linux user namespace with subordinate UID/GID
mappings, so all roles run as distinct effective kernel UIDs on this host without
sudo or host changes.

Only synthetic data and a test-only fake listener are created here.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import fcntl
import json
import os
import pwd
import secrets
import select
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FORMAT = "hearth-isolation/3"
OLD_FORMATS = ("hearth-isolation/1", "hearth-isolation/2")

# Hearth 1.5 IPC contract version 1 (工程師1号 / coordinator message).
SOCKET_OWNER_REL = "runtime/owner/owner.sock"
SOCKET_AGENT_REL = "runtime/agent/agent.sock"
# Ember and the model server listen themselves, each for one other role.
SOCKET_EMBER_REL = "runtime/ember/ember.sock"
SOCKET_INFERENCE_REL = "runtime/inference/inference.sock"
PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 1024 * 1024

OWNER_TOKEN = "hearth_owner_synthetic_fixture_only"
AGENT_TOKENS = {
    "agent-a": "hearth_agent_synthetic_fixture_only_agent_a",
    "agent-b": "hearth_agent_synthetic_fixture_only_agent_b",
    "ember": "hearth_agent_synthetic_fixture_only_ember",
}
AGENT_TOKEN = AGENT_TOKENS["agent-a"]  # backward-compatible name for agent-a
DB_MARKER = "hearth synthetic fixture; not a Hearth database"

CLONE_NEWUSER = 0x10000000
CLONE_NEWPID = 0x20000000
PR_SET_PDEATHSIG = 1
PR_SET_NO_NEW_PRIVS = 38
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)
DESTROY_WAIT_SECONDS = 5.0

# In the namespace, inner 0 maps the invoking user and acts only as the trusted
# bootstrap/supervisor (equivalent to a host administrator). The identities
# have distinct UIDs and primary GIDs. Channel groups are separate groups used
# only for socket/directory access grants. The web gateway runs as the owner.
ROLES = ("core", "owner", "agent-a", "agent-b", "ember", "inference")
AGENTS = ("agent-a", "agent-b", "ember")  # those with a credential for the agent channel
AGENT_NAME = AGENTS[0]  # backward-compatible default agent name
ROLE_ALIASES = {"agent": "agent-a"}
ROLE_CHOICES = (*ROLES, "agent")
ROLE_ID = {"core": 1, "owner": 2, "agent-a": 3, "agent-b": 4, "ember": 7, "inference": 8}
ROLE_GID = {"core": 1, "owner": 2, "agent-a": 3, "agent-b": 4, "ember": 7, "inference": 8}
CHANNEL_GID = {"owner": 5, "agent": 6, "ember": 9, "inference": 10}
CHANNEL_NAMES = ("owner", "agent", "ember", "inference")
# Supplementary groups only; each identity's primary GID is ROLE_GID[role]. The groups
# of the last two channels hold only who connects: the listener gives its socket the
# group through a set-group-id directory.
ROLE_GROUPS = {
    "core": [CHANNEL_GID["owner"], CHANNEL_GID["agent"]],
    "owner": [CHANNEL_GID["owner"], CHANNEL_GID["ember"]],
    "agent-a": [CHANNEL_GID["agent"]],
    "agent-b": [CHANNEL_GID["agent"]],
    "ember": [CHANNEL_GID["agent"], CHANNEL_GID["inference"]],
    "inference": [],
}
MIN_UID_IDS = max(ROLE_ID.values())
MIN_GID_IDS = max([*ROLE_GID.values(), *CHANNEL_GID.values()])

# Who listens where while the layout is verified.
FAKE_LISTENERS = (
    ("core", ("owner", "agent")), ("ember", ("ember",)), ("inference", ("inference",)),
)

SINGLE_USER_MODE = "single-user"
USERNS_MODE = "userns-separated"


# What ``verify-separation`` has to have seen before it may say "verified". These are
# literals on purpose, and must not be derived from the constants above, which the
# layout is built from: a check that was lost or weakened must be noticed.
IDENTITY_CHECK = "six_distinct_identities_and_separate_channel_groups"
REQUIRED_LAYOUT_CHECKS: dict[str, dict[str, Any]] = {
    IDENTITY_CHECK: {
        "inner_roles": {
            "core": 1, "owner": 2, "agent-a": 3, "agent-b": 4, "ember": 7, "inference": 8,
        },
        "inner_primary_gids": {
            "core": 1, "owner": 2, "agent-a": 3, "agent-b": 4, "ember": 7, "inference": 8,
        },
        "channel_gids": {"owner": 5, "agent": 6, "ember": 9, "inference": 10},
        "supplementary_groups": {
            "core": [5, 6],
            "owner": [5, 9],
            "agent-a": [6],
            "agent-b": [6],
            "ember": [6, 10],
            "inference": [],
        },
    },
    "root": {"kind": "dir", "uid": 0, "gid": 0, "mode": 0o711},
    "data_dir": {"kind": "dir", "uid": 1, "gid": 1, "mode": 0o700},
    "database": {"kind": "file", "uid": 1, "gid": 1, "mode": 0o600},
    "runtime_dir": {"kind": "dir", "uid": 1, "gid": 1, "mode": 0o711},
    "runtime_owner_dir": {"kind": "dir", "uid": 1, "gid": 5, "mode": 0o750},
    "runtime_agent_dir": {"kind": "dir", "uid": 1, "gid": 6, "mode": 0o750},
    "owner_dir": {"kind": "dir", "uid": 2, "gid": 2, "mode": 0o700},
    "owner_credential": {"kind": "file", "uid": 2, "gid": 2, "mode": 0o600},
    "agents_root": {"kind": "dir", "uid": 0, "gid": 0, "mode": 0o711},
    "agent_a_dir": {"kind": "dir", "uid": 3, "gid": 3, "mode": 0o700},
    "agent_a_credential": {"kind": "file", "uid": 3, "gid": 3, "mode": 0o600},
    "agent_b_dir": {"kind": "dir", "uid": 4, "gid": 4, "mode": 0o700},
    "agent_b_credential": {"kind": "file", "uid": 4, "gid": 4, "mode": 0o600},
    "owner_socket": {"kind": "socket", "uid": 1, "gid": 5, "mode": 0o660},
    "agent_socket": {"kind": "socket", "uid": 1, "gid": 6, "mode": 0o660},
    "gateway_state_dir": {"kind": "dir", "uid": 2, "gid": 2, "mode": 0o700},
    "ember_dir": {"kind": "dir", "uid": 7, "gid": 7, "mode": 0o700},
    "ember_credential": {"kind": "file", "uid": 7, "gid": 7, "mode": 0o600},
    "ember_state_dir": {"kind": "dir", "uid": 7, "gid": 7, "mode": 0o700},
    "runtime_ember_dir": {"kind": "dir", "uid": 7, "gid": 9, "mode": 0o2750},
    "runtime_inference_dir": {"kind": "dir", "uid": 8, "gid": 10, "mode": 0o2750},
    "ember_socket": {"kind": "socket", "uid": 7, "gid": 9, "mode": 0o660},
    "inference_socket": {"kind": "socket", "uid": 8, "gid": 10, "mode": 0o660},
}
REQUIRED_PROBES: dict[str, dict[str, str]] = {
    "core": {
        "core_effective_inner_uid": "1",
        "core_effective_primary_gid": "1",
        "core_effective_supplementary_groups": "[5, 6]",
        "core_reads_database": "allowed",
        "core_reads_owner_credential": "denied",
        "core_reads_agent_a_credential": "denied",
        "core_reads_agent_b_credential": "denied",
        "core_writes_data_dir": "allowed",
        "core_reads_ember_credential": "denied",
        "core_connects_ember_socket": "denied",
        "core_connects_inference_socket": "denied",
    },
    "owner": {
        "owner_effective_inner_uid": "2",
        "owner_effective_primary_gid": "2",
        "owner_effective_supplementary_groups": "[5, 9]",
        "owner_reads_own_credential": "allowed",
        "owner_connects_owner_socket_positive_control": "allowed",
        "owner_connects_agent_socket": "denied",
        "owner_reads_database": "denied",
        "owner_lists_data_dir": "denied",
        "owner_reads_agent_a_credential": "denied",
        "owner_lists_agent_a_dir": "denied",
        "owner_reads_agent_b_credential": "denied",
        "owner_lists_agent_b_dir": "denied",
        "owner_reads_ember_credential": "denied",
        "owner_lists_ember_state_dir": "denied",
        "owner_connects_ember_socket_positive_control": "allowed",
        "owner_connects_inference_socket": "denied",
    },
    **{
        role: {
            f"{prefix}_effective_inner_uid": number,
            f"{prefix}_effective_primary_gid": number,
            f"{prefix}_effective_supplementary_groups": "[6]",
            f"{prefix}_reads_own_credential": "allowed",
            f"{prefix}_reads_other_agent_credential": "denied",
            f"{prefix}_lists_other_agent_dir": "denied",
            f"{prefix}_reads_database": "denied",
            f"{prefix}_lists_data_dir": "denied",
            f"{prefix}_reads_owner_credential": "denied",
            f"{prefix}_lists_owner_dir": "denied",
            f"{prefix}_connects_agent_socket_positive_control": "allowed",
            f"{prefix}_connects_owner_socket": "denied",
            f"{prefix}_lists_root_dir": "denied",
            f"{prefix}_writes_own_dir": "allowed",
            f"{prefix}_cannot_create_in_agents_root": "denied",
            f"{prefix}_cannot_rename_other_agent_dir": "denied",
            f"{prefix}_reads_ember_credential": "denied",
            f"{prefix}_lists_ember_state_dir": "denied",
            f"{prefix}_connects_ember_socket": "denied",
            f"{prefix}_connects_inference_socket": "denied",
        }
        for role, prefix, number in (("agent-a", "agent_a", "3"), ("agent-b", "agent_b", "4"))
    },
    "ember": {
        "ember_effective_inner_uid": "7",
        "ember_effective_primary_gid": "7",
        "ember_effective_supplementary_groups": "[6, 10]",
        "ember_reads_own_credential": "allowed",
        "ember_writes_own_state_dir": "allowed",
        "ember_connects_agent_socket_positive_control": "allowed",
        "ember_connects_inference_socket_positive_control": "allowed",
        "ember_connects_owner_socket": "denied",
        "ember_reads_database": "denied",
        "ember_lists_data_dir": "denied",
        "ember_reads_owner_credential": "denied",
        "ember_lists_owner_dir": "denied",
        "ember_lists_gateway_state_dir": "denied",
        "ember_reads_agent_a_credential": "denied",
        "ember_reads_agent_b_credential": "denied",
        "ember_lists_root_dir": "denied",
    },
    "inference": {
        "inference_effective_inner_uid": "8",
        "inference_effective_primary_gid": "8",
        "inference_effective_supplementary_groups": "[]",
        "inference_connects_inference_socket_positive_control": "allowed",
        "inference_connects_owner_socket": "denied",
        "inference_connects_agent_socket": "denied",
        "inference_connects_ember_socket": "denied",
        "inference_reads_database": "denied",
        "inference_lists_data_dir": "denied",
        "inference_reads_owner_credential": "denied",
        "inference_lists_gateway_state_dir": "denied",
        "inference_reads_agent_a_credential": "denied",
        "inference_reads_agent_b_credential": "denied",
        "inference_reads_ember_credential": "denied",
        "inference_lists_ember_state_dir": "denied",
        "inference_lists_root_dir": "denied",
    },
}


class IsolationError(Exception):
    """A user-facing setup or verification error."""


class PrerequisiteError(IsolationError):
    """The host lacks what separate users need. Only ``preflight`` finds this out.

    Whatever goes wrong after it is a failure, and never "unverified".
    """


@dataclass(frozen=True)
class SubIdRange:
    start: int
    count: int


def parse_subid(path: str, users: Collection[str], min_count: int = 1) -> SubIdRange | None:
    """Return the first subordinate ID range with enough IDs for a user name or number."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    fallback: SubIdRange | None = None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(":")
        if len(parts) != 3 or parts[0] not in users:
            continue
        try:
            start, count = int(parts[1]), int(parts[2])
        except ValueError:
            continue
        if count >= min_count:
            return SubIdRange(start, count)
        if count > 0 and fallback is None:
            fallback = SubIdRange(start, count)
    return fallback


def normalise_role(role: str, agent_name: str | None = None) -> str:
    """Resolve canonical identity names and the legacy ``agent`` alias."""
    if role in ROLE_ALIASES:
        role = ROLE_ALIASES[role]
        if agent_name is not None:
            if agent_name not in AGENTS:
                raise IsolationError(f"unknown agent name: {agent_name}")
            role = agent_name
    elif agent_name is not None:
        if agent_name not in AGENTS:
            raise IsolationError(f"unknown agent name: {agent_name}")
        if role not in AGENTS:
            raise IsolationError("--agent-name is only valid for agent roles")
        if agent_name != role:
            raise IsolationError(
                f"--agent-name {agent_name!r} conflicts with role {role!r}"
            )
    if role not in ROLES:
        raise IsolationError(f"unknown role: {role}")
    return role


def read_sysctl(path: str) -> int | None:
    try:
        return int(Path(path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _namespace_refusal() -> str:
    """Why the host does not let this user create namespaces, or an empty string.

    Settings do not tell: a security module, a seccomp filter or a used-up limit
    refuses as well. So a child tries it, without any mapping tool.
    """
    reader, writer = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        step = "prctl"
        try:
            _set_pdeathsig()
            step = "unshare(CLONE_NEWUSER)"
            _unshare(CLONE_NEWUSER)
            step = "unshare(CLONE_NEWPID)"
            _unshare(CLONE_NEWPID)
            step = "fork"
            first = os.fork()
            if first:
                _waitpid(first)
            os._exit(0)
        except OSError as exc:
            os.write(writer, f"{step} failed: {exc}".encode())
        finally:
            os._exit(1)
    os.close(writer)
    refusal = _read_all(reader).decode("utf-8", "replace")
    os.close(reader)
    status = _status_to_exit(_waitpid(pid))
    return refusal or (f"the attempt ended with status {status}" if status else "")


def preflight() -> dict[str, Any]:
    """Collect host facts relevant to the unprivileged environment."""
    uid, gid = os.getuid(), os.getgid()
    try:
        user = pwd.getpwuid(uid).pw_name
    except KeyError:
        user = str(uid)
    newuidmap = shutil.which("newuidmap")
    newgidmap = shutil.which("newgidmap")
    subuid = parse_subid("/etc/subuid", (user, str(uid)), MIN_UID_IDS)
    subgid = parse_subid("/etc/subgid", (user, str(uid)), MIN_GID_IDS)
    clone_setting = read_sysctl("/proc/sys/kernel/unprivileged_userns_clone")
    max_namespaces = read_sysctl("/proc/sys/user/max_user_namespaces")
    max_pid_namespaces = read_sysctl("/proc/sys/user/max_pid_namespaces")
    reasons: list[str] = []
    if newuidmap is None:
        reasons.append("newuidmap is not installed")
    if newgidmap is None:
        reasons.append("newgidmap is not installed")
    if subuid is None or subuid.count < MIN_UID_IDS:
        reasons.append(f"no /etc/subuid range of at least {MIN_UID_IDS} IDs for {user}")
    if subgid is None or subgid.count < MIN_GID_IDS:
        reasons.append(f"no /etc/subgid range of at least {MIN_GID_IDS} IDs for {user}")
    if clone_setting == 0:
        reasons.append("kernel.unprivileged_userns_clone is 0")
    if max_namespaces == 0:
        reasons.append("user.max_user_namespaces is 0")
    if max_pid_namespaces == 0:
        reasons.append("user.max_pid_namespaces is 0")
    if refusal := _namespace_refusal():
        reasons.append(f"the host refuses unprivileged namespaces: {refusal}")
    return {
        "uid": uid,
        "gid": gid,
        "user": user,
        "newuidmap": newuidmap,
        "newgidmap": newgidmap,
        "subuid": None if subuid is None else {"start": subuid.start, "count": subuid.count},
        "subgid": None if subgid is None else {"start": subgid.start, "count": subgid.count},
        "required_uid_ids": MIN_UID_IDS,
        "required_gid_ids": MIN_GID_IDS,
        "unprivileged_userns_clone": clone_setting,
        "max_user_namespaces": max_namespaces,
        "max_pid_namespaces": max_pid_namespaces,
        "userns_prerequisites_ready": not reasons,
        "userns_prerequisites_reasons": reasons,
        "note": (
            "Real distinct host accounts are not checked or created here; "
            "the documented verification path uses an equivalent unprivileged "
            "user namespace with delegated subordinate IDs."
        ),
    }


Host = tuple[dict[str, Any], SubIdRange, SubIdRange]


def require_host() -> Host:
    """Preflight. A command that needs several namespaces does it once, at its start."""
    info = preflight()
    if not info["userns_prerequisites_ready"]:
        raise PrerequisiteError("; ".join(info["userns_prerequisites_reasons"]))
    assert info["subuid"] is not None and info["subgid"] is not None
    uid_range = SubIdRange(info["subuid"]["start"], info["subuid"]["count"])
    gid_range = SubIdRange(info["subgid"]["start"], info["subgid"]["count"])
    return info, uid_range, gid_range


def check_root_ancestors(root: Path) -> None:
    """Fail early when ancestors would block the mapped role UIDs from entering.

    The role processes run as subordinate UIDs, which are "other" on the host
    filesystem. Every existing ancestor directory therefore needs other-execute.
    """
    current = root.absolute().parent
    while True:
        if current.exists():
            mode = current.stat().st_mode
            if not mode & stat.S_IXOTH:
                raise IsolationError(
                    f"ancestor {current} is not searchable by other users; mapped role UIDs "
                    "cannot traverse it. Use a root path under /tmp (for example "
                    "/tmp/hearth-isolation-$USER)."
                )
        if current == current.parent:
            break
        current = current.parent


def _set_pdeathsig(sig: int = signal.SIGKILL) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    rc = libc.prctl(PR_SET_PDEATHSIG, sig)
    if rc != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def end_with_parent(parent: int) -> None:
    """Get killed when ``parent``, which started this process, ends in any way."""
    _set_pdeathsig(signal.SIGKILL)
    if os.getppid() != parent:
        raise IsolationError("the process that started this one is gone")


def _refuse_new_privileges() -> None:
    """No set-uid or file-capability program can raise this process any more."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def _unshare(namespaces: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.unshare.argtypes = [ctypes.c_int]
    libc.unshare.restype = ctypes.c_int
    if libc.unshare(namespaces) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def _read_all(fd: int) -> bytes:
    chunks: list[bytes] = []
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _read_ready_line(fd: int, timeout: float = 10.0) -> bytes:
    data = b""
    deadline = time.monotonic() + timeout
    while not data.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("namespace child did not become ready")
        readable, _, _ = select.select([fd], [], [], remaining)
        if not readable:
            raise TimeoutError("namespace child did not become ready")
        chunk = os.read(fd, 1)
        if not chunk:
            break
        data += chunk
    return data


def _waitpid(pid: int) -> int:
    while True:
        try:
            _, status = os.waitpid(pid, 0)
            return status
        except InterruptedError:
            continue


def _status_to_exit(status: int) -> int:
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return 1


def _run_in_user_namespace(
    action: Callable[[], Any],
    log_name: str = "isolation",
    on_started: Callable[[int], None] | None = None,
    host: Host | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Fork a child in a new user namespace and run ``action`` after mappings.

    Returns ``(result, metadata)``. ``host`` is an earlier ``require_host()``; without
    it, that is done here. Later refusals by the kernel or the mapping tools raise
    a plain IsolationError.
    """
    info, uid_range, gid_range = host or require_host()
    check_root_ancestors_for = getattr(action, "_root_check", None)
    if check_root_ancestors_for is not None:
        check_root_ancestors_for()
    del log_name

    sync_r, sync_w = os.pipe()
    go_r, go_w = os.pipe()
    res_r, res_w = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(sync_r)
            os.close(go_w)
            os.close(res_r)
            _set_pdeathsig(signal.SIGKILL)
            try:
                try:
                    _unshare(CLONE_NEWUSER)
                except OSError as exc:
                    raise IsolationError(f"unshare(CLONE_NEWUSER) failed: {exc}") from exc
                try:
                    os.setgroups([])
                except OSError:
                    pass
                os.write(sync_w, b"READY\n")
                os.close(sync_w)
                sync_w = -1
                token = os.read(go_r, 1)
                os.close(go_r)
                go_r = -1
                if token != b"G":
                    os._exit(70)
                result = action()
                if result is not None:
                    os.write(res_w, json.dumps(result).encode("utf-8"))
                os.close(res_w)
                res_w = -1
                os._exit(0)
            except BaseException as exc:  # noqa: BLE001 - report cleanly across fork
                message = f"{type(exc).__name__}: {exc}"
                if sync_w != -1:
                    try:
                        os.write(sync_w, f"ERR:{message}\n".encode())
                    except OSError:
                        pass
                try:
                    os.write(
                        res_w,
                        json.dumps({"namespace_error": message}).encode("utf-8"),
                    )
                except OSError:
                    pass
                os._exit(1)
        finally:
            os._exit(1)

    os.close(sync_w)
    os.close(go_r)
    os.close(res_w)
    try:
        try:
            line = _read_ready_line(sync_r).decode("utf-8", "replace").strip()
        except (TimeoutError, OSError) as exc:
            os.close(go_w)
            _waitpid(pid)
            raise IsolationError(f"cannot start user namespace: {exc}") from None
        finally:
            os.close(sync_r)
        if line.startswith("ERR:"):
            os.close(go_w)
            _waitpid(pid)
            os.close(res_r)
            raise IsolationError(line[4:] or "user namespace setup failed")
        if line != "READY":
            os.close(go_w)
            _waitpid(pid)
            os.close(res_r)
            raise IsolationError(f"unexpected namespace handshake: {line!r}")

        map_commands = [
            [
                str(info["newuidmap"]),
                str(pid),
                "0",
                str(os.getuid()),
                "1",
                "1",
                str(uid_range.start),
                str(MIN_UID_IDS),
            ],
            [
                str(info["newgidmap"]),
                str(pid),
                "0",
                str(os.getgid()),
                "1",
                "1",
                str(gid_range.start),
                str(MIN_GID_IDS),
            ],
        ]
        for command in map_commands:
            try:
                completed = subprocess.run(command, capture_output=True, text=True, check=False)
                detail = (completed.stderr or completed.stdout).strip()
                problem = str(detail or completed.returncode) if completed.returncode else ""
            except OSError as exc:
                problem = str(exc)
            if problem:
                os.close(go_w)
                _waitpid(pid)
                os.close(res_r)
                raise IsolationError(
                    f"{Path(command[0]).name} failed for PID {pid}: {problem}"
                )
        if on_started is not None:
            on_started(pid)
        # Whoever learned the pid may have ended it already, which its status then tells.
        with contextlib.suppress(BrokenPipeError):
            os.write(go_w, b"G")
        os.close(go_w)
        status = _waitpid(pid)
        payload = _read_all(res_r)
        os.close(res_r)
        exit_code = _status_to_exit(status)
        outcome: dict[str, Any] | None = None
        if payload:
            try:
                decoded = json.loads(payload.decode("utf-8"))
                if isinstance(decoded, dict):
                    outcome = decoded
            except (UnicodeDecodeError, json.JSONDecodeError):
                outcome = {"namespace_error": "invalid result payload from namespace child"}
        meta = {
            "exit_code": exit_code,
            "uid_map": f"0 {os.getuid()} 1\n1 {uid_range.start} {MIN_UID_IDS}\n",
            "gid_map": f"0 {os.getgid()} 1\n1 {gid_range.start} {MIN_GID_IDS}\n",
            "outer_uids": {role: uid_range.start + ROLE_ID[role] - 1 for role in ROLES},
            "outer_gids": {role: gid_range.start + ROLE_GID[role] - 1 for role in ROLES},
        }
        return outcome, meta
    finally:
        for fd in (go_w, res_r):
            try:
                os.close(fd)
            except OSError:
                pass


def _with_root_check(action: Callable[[], Any], root: Path) -> Callable[[], Any]:
    def wrapper() -> Any:
        return action()

    wrapper._root_check = lambda: check_root_ancestors(root)  # type: ignore[attr-defined]
    return wrapper


def _normalise_root(root: str | os.PathLike[str]) -> Path:
    path = Path(root).expanduser().absolute()
    if path.is_symlink():
        raise IsolationError(f"root must not be a symlink: {path}")
    return path


def _check_absent_or_empty(root: Path) -> None:
    if root.exists():
        if not root.is_dir() or root.is_symlink():
            raise IsolationError(f"root exists and is not a directory: {root}")
        try:
            entries = list(root.iterdir())
        except OSError as exc:
            raise IsolationError(f"cannot inspect root {root}: {exc}") from None
        if entries:
            raise IsolationError(f"root directory is not empty: {root}")


def _mkdir_owned(path: Path, uid: int, gid: int, mode: int) -> None:
    os.mkdir(path, 0o700)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def _write_file_owned(path: Path, uid: int, gid: int, mode: int, data: str) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data.encode("utf-8"))
    finally:
        os.close(fd)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def _create_synthetic_database(path: Path, uid: int, gid: int, chown: bool) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE synthetic_records ("
            "id INTEGER PRIMARY KEY, label TEXT NOT NULL, body TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO synthetic_records (label, body) VALUES (?, ?)",
            ("database-permission-probe", DB_MARKER),
        )
        conn.commit()
    finally:
        conn.close()
    if chown:
        os.chown(path, uid, gid)
    os.chmod(path, 0o600)


def _write_manifest(root: Path, manifest: dict[str, Any], uid: int, gid: int) -> None:
    _write_file_owned(
        root / "isolation.json",
        uid,
        gid,
        0o600,
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
    )


def _agents_manifest(root: Path) -> dict[str, dict[str, str]]:
    return {
        name: {
            "name": name,
            "dir": str(root / "agents" / name),
            "credential": str(root / "agents" / name / "credential"),
        }
        for name in AGENTS
    }


def prepare_single_user(root_value: str | os.PathLike[str]) -> dict[str, Any]:
    """Create the single-user development layout (same UID for all roles)."""
    root = _normalise_root(root_value)
    _check_absent_or_empty(root)
    if not root.exists():
        root.parent.mkdir(parents=True, exist_ok=True)
        os.mkdir(root, 0o700)
    os.chmod(root, 0o700)
    uid, gid = os.getuid(), os.getgid()
    roles = {
        role: {
            "uid": uid,
            "gid": gid,
            "groups": [gid],
            "outer_uid": uid,
            "outer_gid": gid,
        }
        for role in ROLES
    }
    agents = _agents_manifest(root)
    channel_groups = {
        channel: {"gid": gid, "outer_gid": gid} for channel in CHANNEL_NAMES
    }
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "mode": SINGLE_USER_MODE,
        "root": str(root),
        "data_dir": str(root / "data"),
        "database": str(root / "data" / "hearth.db"),
        "runtime_dir": str(root / "runtime"),
        "owner_socket": str(root / SOCKET_OWNER_REL),
        "agent_socket": str(root / SOCKET_AGENT_REL),
        "ember_socket": str(root / SOCKET_EMBER_REL),
        "inference_socket": str(root / SOCKET_INFERENCE_REL),
        "gateway_state_dir": str(root / "owner" / "web"),
        "ember_state_dir": str(root / "agents" / "ember" / "state"),
        "owner_dir": str(root / "owner"),
        "owner_credential": str(root / "owner" / "credential"),
        "agents_root": str(root / "agents"),
        "agent_name": AGENTS[0],
        "agent_dir": agents[AGENTS[0]]["dir"],
        "agent_credential": agents[AGENTS[0]]["credential"],
        "agent_names": list(AGENTS),
        "agents": agents,
        "roles": roles,
        "channel_groups": channel_groups,
        "synthetic_only": True,
        "synthetic_database_note": DB_MARKER,
        "contract": {
            "protocol": PROTOCOL_VERSION,
            "framing": "4-byte unsigned big-endian length + UTF-8 JSON object",
            "max_frame_bytes": MAX_FRAME_BYTES,
            "handshake": {"protocol": PROTOCOL_VERSION, "credential": "<token>"},
            "sockets": ["runtime/owner/owner.sock", "runtime/agent/agent.sock"],
            "single_user_modes": {"directories": "0700", "sockets": "0600"},
        },
    }
    # Single-user mode keeps every directory private under a 0700 root.
    os.chmod(root, 0o700)
    relative_dirs = [
        ("data", 0o700),
        ("runtime", 0o700),
        ("runtime/owner", 0o700),
        ("runtime/agent", 0o700),
        ("runtime/ember", 0o700),
        ("runtime/inference", 0o700),
        ("owner", 0o700),
        ("owner/web", 0o700),
        ("agents", 0o700),
    ] + [("agents/" + name, 0o700) for name in AGENTS]
    relative_dirs.append(("agents/ember/state", 0o700))
    for relative, mode in relative_dirs:
        path = root / relative
        os.mkdir(path, mode)
        os.chmod(path, mode)
    _create_synthetic_database(root / "data" / "hearth.db", uid, gid, chown=False)
    _write_file_owned(root / "owner" / "credential", uid, gid, 0o600, OWNER_TOKEN + "\n")
    for name in AGENTS:
        _write_file_owned(
            root / "agents" / name / "credential",
            uid,
            gid,
            0o600,
            AGENT_TOKENS[name] + "\n",
        )
    _write_manifest(root, manifest, uid, gid)
    return manifest


def _prepare_userns_layout_in_namespace(root: Path) -> dict[str, Any]:
    """Run inside the user namespace as inner UID 0 (mapped invoking user)."""
    if os.getuid() != 0:
        raise IsolationError("namespace bootstrap is not inner uid 0")
    _check_absent_or_empty(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    if not root.exists():
        os.mkdir(root, 0o700)
    os.chown(root, 0, 0)
    os.chmod(root, 0o711)

    uid_map = Path("/proc/self/uid_map").read_text(encoding="utf-8")
    gid_map = Path("/proc/self/gid_map").read_text(encoding="utf-8")

    def outer_for(map_text: str, inner: int) -> int:
        for line in map_text.splitlines():
            parts = line.split()
            if len(parts) == 3:
                inside, outside, count = (int(part) for part in parts)
                if inside <= inner < inside + count:
                    return outside + (inner - inside)
        raise IsolationError(f"inner id {inner} is not mapped")

    roles: dict[str, dict[str, Any]] = {}
    for role in ROLES:
        uid = ROLE_ID[role]
        gid = ROLE_GID[role]
        roles[role] = {
            "uid": uid,
            "gid": gid,
            "groups": list(ROLE_GROUPS[role]),
            "outer_uid": outer_for(uid_map, uid),
            "outer_gid": outer_for(gid_map, gid),
        }
    agents = _agents_manifest(root)
    channel_groups = {
        channel: {
            "gid": CHANNEL_GID[channel],
            "outer_gid": outer_for(gid_map, CHANNEL_GID[channel]),
        }
        for channel in CHANNEL_NAMES
    }
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "mode": USERNS_MODE,
        "root": str(root),
        "data_dir": str(root / "data"),
        "database": str(root / "data" / "hearth.db"),
        "runtime_dir": str(root / "runtime"),
        "owner_socket": str(root / SOCKET_OWNER_REL),
        "agent_socket": str(root / SOCKET_AGENT_REL),
        "ember_socket": str(root / SOCKET_EMBER_REL),
        "inference_socket": str(root / SOCKET_INFERENCE_REL),
        "gateway_state_dir": str(root / "owner" / "web"),
        "ember_state_dir": str(root / "agents" / "ember" / "state"),
        "owner_dir": str(root / "owner"),
        "owner_credential": str(root / "owner" / "credential"),
        "agents_root": str(root / "agents"),
        "agent_name": AGENTS[0],
        "agent_dir": agents[AGENTS[0]]["dir"],
        "agent_credential": agents[AGENTS[0]]["credential"],
        "agent_names": list(AGENTS),
        "agents": agents,
        "roles": roles,
        "channel_groups": channel_groups,
        "uid_map": uid_map,
        "gid_map": gid_map,
        "synthetic_only": True,
        "synthetic_database_note": DB_MARKER,
        "contract": {
            "protocol": PROTOCOL_VERSION,
            "framing": "4-byte unsigned big-endian length + UTF-8 JSON object",
            "max_frame_bytes": MAX_FRAME_BYTES,
            "handshake": {"protocol": PROTOCOL_VERSION, "credential": "<token>"},
            "sockets": ["runtime/owner/owner.sock", "runtime/agent/agent.sock"],
            "separated_modes": {
                "runtime_dirs": "0750 core:<channel-group>",
                "sockets": "0660 core:<channel-group>",
            },
        },
    }

    core_uid = ROLE_ID["core"]
    core_gid = ROLE_GID["core"]
    owner_uid, owner_gid = ROLE_ID["owner"], ROLE_GID["owner"]
    owner_channel_gid = CHANNEL_GID["owner"]
    agent_channel_gid = CHANNEL_GID["agent"]

    _mkdir_owned(root / "data", core_uid, core_gid, 0o700)
    _create_synthetic_database(root / "data" / "hearth.db", core_uid, core_gid, chown=True)
    _mkdir_owned(root / "runtime", core_uid, core_gid, 0o711)
    _mkdir_owned(root / "runtime" / "owner", core_uid, owner_channel_gid, 0o750)
    _mkdir_owned(root / "runtime" / "agent", core_uid, agent_channel_gid, 0o750)
    for name in ("ember", "inference"):
        # Files made here get the channel's group, though the listener is not in it.
        _mkdir_owned(root / "runtime" / name, ROLE_ID[name], CHANNEL_GID[name], 0o2750)
    _mkdir_owned(root / "owner", owner_uid, owner_gid, 0o700)
    _mkdir_owned(root / "owner" / "web", owner_uid, owner_gid, 0o700)
    _write_file_owned(
        root / "owner" / "credential", owner_uid, owner_gid, 0o600, OWNER_TOKEN + "\n"
    )
    _mkdir_owned(root / "agents", 0, 0, 0o711)
    for name in AGENTS:
        uid = ROLE_ID[name]
        gid = ROLE_GID[name]
        _mkdir_owned(root / "agents" / name, uid, gid, 0o700)
        _write_file_owned(
            root / "agents" / name / "credential",
            uid,
            gid,
            0o600,
            AGENT_TOKENS[name] + "\n",
        )
    _mkdir_owned(root / "agents" / "ember" / "state", ROLE_ID["ember"], ROLE_GID["ember"], 0o700)
    _write_manifest(root, manifest, 0, 0)
    return manifest


@contextlib.contextmanager
def _emptied_on_failure(root: Path) -> Iterator[None]:
    """Without a manifest, ``destroy`` would refuse the remains of a failed layout."""
    mode = stat.S_IMODE(root.stat().st_mode) if root.exists() else None
    try:
        yield
    except BaseException:
        if root.exists():
            shutil.rmtree(root)
        if mode is not None:
            os.mkdir(root)
            os.chmod(root, mode)
        raise


def prepare_userns(root_value: str | os.PathLike[str]) -> dict[str, Any]:
    root = _normalise_root(root_value)
    _check_absent_or_empty(root)

    def prepare() -> dict[str, Any]:
        _check_absent_or_empty(root)
        with _emptied_on_failure(root):
            return _prepare_userns_layout_in_namespace(root)

    action = _with_root_check(prepare, root)
    result, _meta = _run_in_user_namespace(action)
    if result is None or "namespace_error" in result:
        raise IsolationError(
            "userns preparation failed: "
            + (result or {}).get("namespace_error", "no result returned")
        )
    return result


def _load_manifest(root_value: str | os.PathLike[str]) -> dict[str, Any]:
    root = _normalise_root(root_value)
    manifest_path = root / "isolation.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise IsolationError(f"cannot read isolation manifest {manifest_path}: {exc}") from None
    except json.JSONDecodeError as exc:
        raise IsolationError(f"invalid isolation manifest {manifest_path}: {exc}") from None
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        if isinstance(manifest, dict) and manifest.get("format") in OLD_FORMATS:
            raise IsolationError(
                f"layout uses the old {manifest['format']} format; destroy and "
                f"recreate it with the current tool: {manifest_path}"
            )
        raise IsolationError(f"unsupported isolation manifest format: {manifest_path}")
    recorded = manifest.get("root")
    if not isinstance(recorded, str) or os.path.realpath(recorded) != os.path.realpath(root):
        # Every path in it would lead into another layout.
        raise IsolationError(f"the manifest in {root} describes another root: {recorded!r}")
    return manifest


@contextlib.contextmanager
def layout_lock(root: Path, *, exclusive: bool = False) -> Iterator[None]:
    """Shared while roles run, exclusive to remove the layout.

    The launcher's own processes inherit the lock, so it also outlives a killed
    wrapper until they are gone. Roles cannot open the root, nor take the lock.
    """
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        deadline = time.monotonic() + (DESTROY_WAIT_SECONDS if exclusive else 0)
        while True:
            try:
                fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise IsolationError(
                        f"roles are still running in {root}; stop them first"
                        if exclusive
                        else f"{root} is being removed"
                    ) from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def _drop_privileges(role: str, manifest: dict[str, Any]) -> None:
    info = manifest["roles"][role]
    os.setgroups(list(info["groups"]))
    os.setgid(int(info["gid"]))
    os.setuid(int(info["uid"]))
    expected_groups = sorted(int(group) for group in info["groups"])
    if (
        os.getuid() != int(info["uid"])
        or os.getgid() != int(info["gid"])
        or sorted(os.getgroups()) != expected_groups
    ):
        raise IsolationError(f"failed to switch to role {role}")
    # The kernel clears the parent-death signal when the UID changes.
    _set_pdeathsig(signal.SIGKILL)


def _open_denied_check(path: str) -> tuple[str, int | None]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        return "denied", exc.errno
    else:
        try:
            os.read(fd, 64)
        finally:
            os.close(fd)
        return "allowed", None


def _connect_check(path: str) -> tuple[str, int | None]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(3.0)
    try:
        sock.connect(path)
        return "allowed", None
    except OSError as exc:
        return "denied", exc.errno
    finally:
        sock.close()


def _check(
    name: str,
    expected: str,
    actual: str,
    err: int | None = None,
    *,
    require_eacces_on_denial: bool = True,
) -> dict[str, Any]:
    ok = actual == expected
    if ok and expected == "denied" and require_eacces_on_denial:
        ok = err == errno.EACCES
    entry: dict[str, Any] = {
        "name": name,
        "expected": expected,
        "actual": actual,
        "ok": ok,
    }
    if err is not None:
        entry["errno"] = err
        entry["error_name"] = errno.errorcode.get(err, str(err))
    return entry


def _probe_role(role: str, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    paths = manifest
    checks: list[dict[str, Any]] = []

    def expect_open(name: str, path: str, allowed: bool) -> None:
        actual, err = _open_denied_check(path)
        checks.append(_check(name, "allowed" if allowed else "denied", actual, err))

    def expect_connect(name: str, path: str, allowed: bool) -> None:
        actual, err = _connect_check(path)
        checks.append(_check(name, "allowed" if allowed else "denied", actual, err))

    def expect_listdir(name: str, path: str, allowed: bool) -> None:
        try:
            os.listdir(path)
            actual, err = "allowed", None
        except OSError as exc:
            actual, err = "denied", exc.errno
        checks.append(_check(name, "allowed" if allowed else "denied", actual, err))

    def expect_create(name: str, directory: str, allowed: bool) -> None:
        probe_file = Path(directory) / f"{role}-probe.tmp"
        try:
            fd = os.open(probe_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            os.unlink(probe_file)
            actual, err = "allowed", None
        except OSError as exc:
            actual, err = "denied", exc.errno
        checks.append(_check(name, "allowed" if allowed else "denied", actual, err))

    prefix = role.replace("-", "_")
    ember = paths["agents"]["ember"]
    if role in ("agent-a", "agent-b"):
        own_agent = paths["agents"][role]
        other_name = "agent-b" if role == "agent-a" else "agent-a"
        other_agent = paths["agents"][other_name]
        expect_open(f"{prefix}_reads_own_credential", own_agent["credential"], True)
        expect_open(
            f"{prefix}_reads_other_agent_credential", other_agent["credential"], False
        )
        expect_listdir(f"{prefix}_lists_other_agent_dir", other_agent["dir"], False)
        expect_open(f"{prefix}_reads_database", paths["database"], False)
        expect_listdir(f"{prefix}_lists_data_dir", paths["data_dir"], False)
        expect_open(f"{prefix}_reads_owner_credential", paths["owner_credential"], False)
        expect_listdir(f"{prefix}_lists_owner_dir", paths["owner_dir"], False)
        expect_connect(
            f"{prefix}_connects_agent_socket_positive_control",
            paths["agent_socket"],
            True,
        )
        expect_connect(f"{prefix}_connects_owner_socket", paths["owner_socket"], False)
        expect_listdir(f"{prefix}_lists_root_dir", paths["root"], False)
        # Own workspace must be writable; credentials stay private.
        probe_file = Path(own_agent["dir"]) / "probe.tmp"
        try:
            fd = os.open(
                probe_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
            )
            os.close(fd)
            os.unlink(probe_file)
            actual, err = "allowed", None
        except OSError as exc:
            actual, err = "denied", exc.errno
        checks.append(_check(f"{prefix}_writes_own_dir", "allowed", actual, err))
        # The shared agents root is traverse-only; agents cannot add or rename.
        probe_file = Path(paths["agents_root"]) / f"{prefix}-probe.tmp"
        try:
            fd = os.open(
                probe_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
            )
            os.close(fd)
            os.unlink(probe_file)
            actual, err = "allowed", None
        except OSError as exc:
            actual, err = "denied", exc.errno
        checks.append(
            _check(f"{prefix}_cannot_create_in_agents_root", "denied", actual, err)
        )
        rename_target = Path(paths["agents_root"]) / f"{prefix}-rename-probe"
        try:
            os.rename(other_agent["dir"], rename_target)
            try:
                os.rename(rename_target, other_agent["dir"])
            except OSError:
                pass
            actual, err = "allowed", None
        except OSError as exc:
            actual, err = "denied", exc.errno
        checks.append(
            _check(f"{prefix}_cannot_rename_other_agent_dir", "denied", actual, err)
        )
        expect_open(f"{prefix}_reads_ember_credential", ember["credential"], False)
        expect_listdir(f"{prefix}_lists_ember_state_dir", paths["ember_state_dir"], False)
        expect_connect(f"{prefix}_connects_ember_socket", paths["ember_socket"], False)
        expect_connect(f"{prefix}_connects_inference_socket", paths["inference_socket"], False)
    elif role == "owner":
        expect_open("owner_reads_own_credential", paths["owner_credential"], True)
        expect_connect("owner_connects_owner_socket_positive_control", paths["owner_socket"], True)
        expect_connect("owner_connects_agent_socket", paths["agent_socket"], False)
        expect_open("owner_reads_database", paths["database"], False)
        expect_listdir("owner_lists_data_dir", paths["data_dir"], False)
        expect_open(
            "owner_reads_agent_a_credential",
            paths["agents"]["agent-a"]["credential"],
            False,
        )
        expect_listdir("owner_lists_agent_a_dir", paths["agents"]["agent-a"]["dir"], False)
        expect_open(
            "owner_reads_agent_b_credential",
            paths["agents"]["agent-b"]["credential"],
            False,
        )
        expect_listdir("owner_lists_agent_b_dir", paths["agents"]["agent-b"]["dir"], False)
        expect_open("owner_reads_ember_credential", ember["credential"], False)
        expect_listdir("owner_lists_ember_state_dir", paths["ember_state_dir"], False)
        expect_connect("owner_connects_ember_socket_positive_control", paths["ember_socket"], True)
        expect_connect("owner_connects_inference_socket", paths["inference_socket"], False)
    elif role == "core":
        expect_open("core_reads_database", paths["database"], True)
        expect_open("core_reads_owner_credential", paths["owner_credential"], False)
        expect_open(
            "core_reads_agent_a_credential",
            paths["agents"]["agent-a"]["credential"],
            False,
        )
        expect_open(
            "core_reads_agent_b_credential",
            paths["agents"]["agent-b"]["credential"],
            False,
        )
        probe_file = Path(paths["data_dir"]) / "probe.tmp"
        try:
            fd = os.open(
                probe_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
            )
            os.close(fd)
            os.unlink(probe_file)
            actual, err = "allowed", None
        except OSError as exc:
            actual, err = "denied", exc.errno
        checks.append(_check("core_writes_data_dir", "allowed", actual, err))
        expect_open("core_reads_ember_credential", ember["credential"], False)
        expect_connect("core_connects_ember_socket", paths["ember_socket"], False)
        expect_connect("core_connects_inference_socket", paths["inference_socket"], False)
    elif role in ("ember", "inference"):
        if role == "ember":
            expect_open("ember_reads_own_credential", ember["credential"], True)
            expect_create("ember_writes_own_state_dir", paths["ember_state_dir"], True)
            expect_connect(
                "ember_connects_agent_socket_positive_control", paths["agent_socket"], True
            )
            expect_listdir("ember_lists_owner_dir", paths["owner_dir"], False)
        else:
            expect_connect("inference_connects_agent_socket", paths["agent_socket"], False)
            expect_connect("inference_connects_ember_socket", paths["ember_socket"], False)
            expect_open("inference_reads_ember_credential", ember["credential"], False)
            expect_listdir("inference_lists_ember_state_dir", paths["ember_state_dir"], False)
        expect_connect(
            f"{prefix}_connects_inference_socket_positive_control", paths["inference_socket"], True
        )
        expect_connect(f"{prefix}_connects_owner_socket", paths["owner_socket"], False)
        expect_open(f"{prefix}_reads_database", paths["database"], False)
        expect_listdir(f"{prefix}_lists_data_dir", paths["data_dir"], False)
        expect_open(f"{prefix}_reads_owner_credential", paths["owner_credential"], False)
        expect_listdir(f"{prefix}_lists_gateway_state_dir", paths["gateway_state_dir"], False)
        for other, short in (("agent-a", "agent_a"), ("agent-b", "agent_b")):
            expect_open(
                f"{prefix}_reads_{short}_credential", paths["agents"][other]["credential"], False
            )
        expect_listdir(f"{prefix}_lists_root_dir", paths["root"], False)
    else:
        raise IsolationError(f"unknown role: {role}")
    return checks


def _run_probe(role: str, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    read_fd, write_fd = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(read_fd)
            _set_pdeathsig(signal.SIGKILL)
            _drop_privileges(role, manifest)
            checks = _probe_role(role, manifest)
            payload = {
                "checks": checks,
                "uid": os.getuid(),
                "gid": os.getgid(),
                "groups": sorted(os.getgroups()),
            }
            os.write(write_fd, json.dumps(payload).encode("utf-8"))
            os.close(write_fd)
            os._exit(0)
        except BaseException as exc:  # noqa: BLE001
            try:
                os.write(
                    write_fd,
                    json.dumps(
                        {"probe_error": f"{type(exc).__name__}: {exc}", "checks": []}
                    ).encode("utf-8"),
                )
            except OSError:
                pass
            os._exit(1)
    os.close(write_fd)
    received = _read_all(read_fd)
    os.close(read_fd)
    status = _waitpid(pid)
    if not received:
        raise IsolationError(
            f"{role} probe produced no result (exit {_status_to_exit(status)})"
        )
    decoded = json.loads(received.decode("utf-8"))
    if "probe_error" in decoded:
        raise IsolationError(f"{role} probe failed: {decoded['probe_error']}")
    checks = list(decoded["checks"])
    prefix = role.replace("-", "_")
    expected_groups = sorted(int(group) for group in manifest["roles"][role]["groups"])
    checks.insert(
        0,
        _check(
            f"{prefix}_effective_supplementary_groups",
            str(expected_groups),
            str(decoded.get("groups")),
        ),
    )
    checks.insert(
        0,
        _check(
            f"{prefix}_effective_primary_gid",
            f"{ROLE_GID[role]}",
            str(decoded.get("gid")),
        ),
    )
    checks.insert(
        0,
        _check(
            f"{prefix}_effective_inner_uid",
            f"{ROLE_ID[role]}",
            str(decoded.get("uid")),
        ),
    )
    return checks


def _listener_loop(
    role: str, channels: tuple[str, ...], manifest: dict[str, Any], ready_fd: int, stop_fd: int
) -> None:
    """Test-only fake listener: accepts connections; it is not Hearth core.

    It binds its channels' paths as the role that serves them, with the separated
    socket ownership and modes (0660, channel group), reports readiness, then
    accepts and closes connections until the stop pipe closes.
    """
    _set_pdeathsig(signal.SIGKILL)
    _drop_privileges(role, manifest)
    sockets: list[socket.socket] = []
    stats: dict[str, dict[str, int]] = {}
    try:
        for channel in channels:
            path = manifest[f"{channel}_socket"]
            if os.path.lexists(path):
                os.unlink(path)
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.bind(path)
            os.chmod(path, 0o660)
            if role == "core":
                # The core role carries both channel groups as supplementary groups
                # so it may set the socket group without CAP_CHOWN.
                os.chown(path, -1, int(manifest["channel_groups"][channel]["gid"]))
            sock.listen(16)
            sock.setblocking(False)
            sockets.append(sock)
            info = os.stat(path)
            stats[channel] = {
                "uid": info.st_uid,
                "gid": info.st_gid,
                "mode": stat.S_IMODE(info.st_mode),
            }
        os.write(ready_fd, (json.dumps({"ready": True, "sockets": stats}) + "\n").encode())
        os.close(ready_fd)
        ready_fd = -1
        while True:
            watched: list[Any] = [*sockets, stop_fd]
            readable, _, _ = select.select(watched, [], [], 0.5)
            if stop_fd in readable:
                break
            for sock in sockets:
                if sock in readable:
                    while True:
                        try:
                            conn, _ = sock.accept()
                        except BlockingIOError:
                            break
                        except OSError:
                            break
                        else:
                            conn.close()
    finally:
        if ready_fd != -1:
            try:
                os.close(ready_fd)
            except OSError:
                pass
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass


def _start_fake_listener(
    role: str, channels: tuple[str, ...], manifest: dict[str, Any]
) -> tuple[int, int, dict[str, Any]]:
    ready_r, ready_w = os.pipe()
    stop_r, stop_w = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(ready_r)
            os.close(stop_w)
            _listener_loop(role, channels, manifest, ready_w, stop_r)
            os._exit(0)
        except BaseException as exc:  # noqa: BLE001
            try:
                error = {"ready": False, "error": f"{type(exc).__name__}: {exc}"}
                os.write(ready_w, (json.dumps(error) + "\n").encode())
            except OSError:
                pass
            os._exit(1)
    os.close(ready_w)
    os.close(stop_r)
    line = _read_ready_line(ready_r, timeout=10.0).decode("utf-8", "replace").strip()
    os.close(ready_r)
    try:
        info = json.loads(line)
    except json.JSONDecodeError:
        os.close(stop_w)
        _waitpid(pid)
        raise IsolationError("fake listener returned invalid readiness data") from None
    if not info.get("ready"):
        os.close(stop_w)
        _waitpid(pid)
        raise IsolationError(f"fake listener failed: {info.get('error', 'unknown error')}")
    return pid, stop_w, info


def _stop_fake_listener(pid: int, stop_w: int) -> None:
    try:
        os.close(stop_w)
    except OSError:
        pass
    try:
        status = _waitpid(pid)
    except ChildProcessError:
        return
    if _status_to_exit(status) != 0:
        raise IsolationError(f"fake listener exited with status {_status_to_exit(status)}")


def _layout_check(
    name: str,
    path: str,
    kind: str,
    uid: int | None,
    gid: int | None,
    mode: int | None,
) -> dict[str, Any]:
    try:
        info = os.lstat(path)
    except OSError as exc:
        return {
            "name": name,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "expected": {"kind": kind, "uid": uid, "gid": gid, "mode": mode},
        }
    actual_kind = (
        "dir"
        if stat.S_ISDIR(info.st_mode)
        else "file"
        if stat.S_ISREG(info.st_mode)
        else "socket"
        if stat.S_ISSOCK(info.st_mode)
        else "other"
    )
    actual = {
        "kind": actual_kind,
        "uid": info.st_uid,
        "gid": info.st_gid,
        "mode": stat.S_IMODE(info.st_mode),
        "mode_octal": oct(stat.S_IMODE(info.st_mode)),
    }
    expected = {"kind": kind, "uid": uid, "gid": gid, "mode": mode}
    compared = {key: actual[key] for key in expected}
    return {
        "name": name,
        "ok": compared == expected,
        "expected": expected,
        "actual": actual,
    }


def _missing_checks(
    layout: list[dict[str, Any]], probes: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Every required check has to be there once, asking for the required answer."""
    failures: list[dict[str, Any]] = []
    for name, pinned in REQUIRED_LAYOUT_CHECKS.items():
        ran_layout = [entry for entry in layout if entry.get("name") == name]
        if len(ran_layout) != 1:
            error = "required check did not run once"
        elif ran_layout[0].get("expected") != pinned:
            error = "required check did not have the required expectation"
        elif not _found(name, pinned, ran_layout[0].get("actual") or {}):
            error = "required check did not find what is required"
        else:
            continue
        failures.append({"name": name, "ok": False, "error": error, "required": pinned})
    for role, required in REQUIRED_PROBES.items():
        ran = [(entry.get("name"), entry.get("expected")) for entry in probes.get(role, [])]
        for name, expected in required.items():
            if [item for item in ran if item[0] == name] != [(name, expected)]:
                failures.append(
                    {
                        "name": name,
                        "role": role,
                        "ok": False,
                        "error": "required check did not run once with the required expectation",
                        "expected": expected,
                    }
                )
    return failures


def _found(name: str, pinned: dict[str, Any], actual: dict[str, Any]) -> bool:
    """Judge what a layout check saw by the required values, not by its own ``ok``."""
    if any(actual.get(key) != value for key, value in pinned.items()):
        return False
    if name != IDENTITY_CHECK:
        return True
    # Outer IDs depend on the host's subordinate range, but no two may coincide.
    outer_uids = list(actual["outer_uids"].values())
    outer_gids = [*actual["outer_gids"].values()]
    outer_gids += [group["outer_gid"] for group in actual["channel_groups"].values()]
    return len(set(outer_uids)) == len(outer_uids) == 6 and len(set(outer_gids)) == 10


def _wrong_answers(probes: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Judge the answers of the required probes in the same way.

    Only EACCES is a denial. A missing file, for one, says nothing about permissions.
    """
    return [
        {**entry, "role": role, "ok": False, "error": "required check got another answer"}
        for role, required in REQUIRED_PROBES.items()
        for entry in probes.get(role, [])
        if (expected := required.get(str(entry.get("name")))) is not None
        and (
            entry.get("actual") != expected
            or (expected == "denied" and entry.get("errno") != errno.EACCES)
        )
    ]


def _verify_layout_in_supervisor(root: Path, keep: bool) -> dict[str, Any]:
    manifest = _prepare_userns_layout_in_namespace(root)
    layout_checks: list[dict[str, Any]] = []
    listeners: list[tuple[int, int]] = []
    listener_sockets: dict[str, Any] = {}
    probe_results: dict[str, list[dict[str, Any]]] = {}
    cleanup: dict[str, Any] = {"removed": False}
    fake_listener_note = (
        "test-only AF_UNIX accept loops as core, ember and inference; not Hearth core; "
        "does not implement handshake or IPC protocol"
    )
    try:
        for role, channels in FAKE_LISTENERS:
            pid, stop, info = _start_fake_listener(role, channels, manifest)
            listeners.append((pid, stop))
            listener_sockets |= info["sockets"]

        core_uid = ROLE_ID["core"]
        core_gid = ROLE_GID["core"]
        owner_uid = ROLE_ID["owner"]
        owner_gid = ROLE_GID["owner"]
        owner_channel_gid = CHANNEL_GID["owner"]
        agent_channel_gid = CHANNEL_GID["agent"]
        agents = manifest["agents"]
        layout_checks = [
            _layout_check("root", manifest["root"], "dir", 0, 0, 0o711),
            _layout_check("data_dir", manifest["data_dir"], "dir", core_uid, core_gid, 0o700),
            _layout_check("database", manifest["database"], "file", core_uid, core_gid, 0o600),
            _layout_check("runtime_dir", manifest["runtime_dir"], "dir", core_uid, core_gid, 0o711),
            _layout_check(
                "runtime_owner_dir",
                str(root / "runtime/owner"),
                "dir",
                core_uid,
                owner_channel_gid,
                0o750,
            ),
            _layout_check(
                "runtime_agent_dir",
                str(root / "runtime/agent"),
                "dir",
                core_uid,
                agent_channel_gid,
                0o750,
            ),
            _layout_check("owner_dir", manifest["owner_dir"], "dir", owner_uid, owner_gid, 0o700),
            _layout_check(
                "owner_credential",
                manifest["owner_credential"],
                "file",
                owner_uid,
                owner_gid,
                0o600,
            ),
            _layout_check("agents_root", manifest["agents_root"], "dir", 0, 0, 0o711),
            _layout_check(
                "agent_a_dir",
                agents["agent-a"]["dir"],
                "dir",
                ROLE_ID["agent-a"],
                ROLE_GID["agent-a"],
                0o700,
            ),
            _layout_check(
                "agent_a_credential",
                agents["agent-a"]["credential"],
                "file",
                ROLE_ID["agent-a"],
                ROLE_GID["agent-a"],
                0o600,
            ),
            _layout_check(
                "agent_b_dir",
                agents["agent-b"]["dir"],
                "dir",
                ROLE_ID["agent-b"],
                ROLE_GID["agent-b"],
                0o700,
            ),
            _layout_check(
                "agent_b_credential",
                agents["agent-b"]["credential"],
                "file",
                ROLE_ID["agent-b"],
                ROLE_GID["agent-b"],
                0o600,
            ),
            _layout_check(
                "owner_socket",
                manifest["owner_socket"],
                "socket",
                core_uid,
                owner_channel_gid,
                0o660,
            ),
            _layout_check(
                "agent_socket",
                manifest["agent_socket"],
                "socket",
                core_uid,
                agent_channel_gid,
                0o660,
            ),
            _layout_check(
                "gateway_state_dir", manifest["gateway_state_dir"], "dir",
                owner_uid, owner_gid, 0o700,
            ),
        ]
        ember_uid, ember_gid = ROLE_ID["ember"], ROLE_GID["ember"]
        for name, path, kind, mode in (
            ("ember_dir", agents["ember"]["dir"], "dir", 0o700),
            ("ember_credential", agents["ember"]["credential"], "file", 0o600),
            ("ember_state_dir", manifest["ember_state_dir"], "dir", 0o700),
        ):
            layout_checks.append(_layout_check(name, path, kind, ember_uid, ember_gid, mode))
        for name in ("ember", "inference"):
            uid, gid, path = ROLE_ID[name], CHANNEL_GID[name], manifest[f"{name}_socket"]
            directory = str(Path(path).parent)
            layout_checks += [
                _layout_check(f"runtime_{name}_dir", directory, "dir", uid, gid, 0o2750),
                _layout_check(f"{name}_socket", path, "socket", uid, gid, 0o660),
            ]
        for role in ROLES:
            probe_results[role] = _run_probe(role, manifest)
    except BaseException as exc:  # noqa: BLE001
        while listeners:
            _stop_fake_listener(*listeners.pop())
        if not keep:
            try:
                shutil.rmtree(root)
                cleanup["removed"] = True
            except OSError as cleanup_exc:
                cleanup["remove_error"] = f"{type(cleanup_exc).__name__}: {cleanup_exc}"
        return {
            "status": "failed",
            "mode": USERNS_MODE,
            "root": str(root),
            "error": f"{type(exc).__name__}: {exc}",
            "layout_checks": layout_checks,
            "probe_checks": probe_results,
            "cleanup": cleanup,
            "scope": {
                "layout_and_connection_probes": "failed",
                "real_handshake_authentication": (
                    "unverified (test-only fake listener; Engineer 1 core/client integration)"
                ),
            },
            "fake_listener": {"note": fake_listener_note},
        }
    while listeners:
        _stop_fake_listener(*listeners.pop())

    mapping = {
        "uid_map": manifest["uid_map"],
        "gid_map": manifest["gid_map"],
        "inner_roles": {role: manifest["roles"][role]["uid"] for role in ROLES},
        "inner_primary_gids": {role: manifest["roles"][role]["gid"] for role in ROLES},
        "outer_uids": {role: manifest["roles"][role]["outer_uid"] for role in ROLES},
        "outer_gids": {role: manifest["roles"][role]["outer_gid"] for role in ROLES},
        "channel_groups": manifest["channel_groups"],
        "channel_gids": {name: manifest["channel_groups"][name]["gid"] for name in CHANNEL_NAMES},
        "supplementary_groups": {
            role: list(manifest["roles"][role]["groups"]) for role in ROLES
        },
    }
    identity_inner_uids = set(mapping["inner_roles"].values())
    identity_outer_uids = set(mapping["outer_uids"].values())
    identity_inner_gids = set(mapping["inner_primary_gids"].values())
    identity_outer_gids = set(mapping["outer_gids"].values())
    channel_inner_gids = {
        entry["gid"] for entry in mapping["channel_groups"].values()
    }
    channel_outer_gids = {
        entry["outer_gid"] for entry in mapping["channel_groups"].values()
    }
    distinct_ok = (
        len(identity_inner_uids) == len(ROLES)
        and len(identity_outer_uids) == len(ROLES)
        and len(identity_inner_gids) == len(ROLES)
        and len(identity_outer_gids) == len(ROLES)
        and len(channel_inner_gids) == len(CHANNEL_NAMES)
        and len(channel_outer_gids) == len(CHANNEL_NAMES)
        and channel_inner_gids.isdisjoint(identity_inner_gids)
        and channel_outer_gids.isdisjoint(identity_outer_gids)
        and mapping["supplementary_groups"] == ROLE_GROUPS
    )
    layout_checks.insert(
        0,
        {
            "name": IDENTITY_CHECK,
            "ok": distinct_ok,
            "expected": {
                "inner_roles": dict(ROLE_ID),
                "inner_primary_gids": dict(ROLE_GID),
                "channel_gids": dict(CHANNEL_GID),
                "supplementary_groups": {role: list(ROLE_GROUPS[role]) for role in ROLES},
            },
            "note": (
                "six distinct identity UIDs and primary GIDs; one group for each channel; "
                "only the owner may reach Ember, and only Ember the model server"
            ),
            "actual": mapping,
        },
    )
    missing = _missing_checks(layout_checks, probe_results) + _wrong_answers(probe_results)
    flat_probe = [
        {**entry, "role": role}
        for role, entries in probe_results.items()
        for entry in entries
    ]
    all_checks = [*layout_checks, *flat_probe, *missing]
    failed = [entry for entry in all_checks if not entry.get("ok")]
    result = {
        "status": "verified" if not failed else "failed",
        "mode": USERNS_MODE,
        "root": str(root),
        "mapping": mapping,
        "scope": {
            "layout_and_connection_probes": "verified" if not failed else "failed",
            "real_handshake_authentication": (
                "unverified (test-only fake listener; Engineer 1 core/client integration)"
            ),
        },
        "layout_checks": layout_checks,
        "probe_checks": probe_results,
        "failed_checks": failed,
        "fake_listener": {
            "note": fake_listener_note,
            "roles": [role for role, _ in FAKE_LISTENERS],
            "scope": "layout and socket-connect probes only",
            "real_handshake_authentication": "unverified (not implemented by fake listener)",
            "sockets": listener_sockets,
            "stopped_cleanly": True,
        },
        "cleanup": cleanup,
    }
    if not keep:
        try:
            shutil.rmtree(root)
            cleanup["removed"] = True
        except OSError as exc:
            cleanup["remove_error"] = f"{type(exc).__name__}: {exc}"
            result["status"] = "failed"
    return result


def _remove_failed_layout(root: Path, host: Host) -> bool:
    try:
        shutil.rmtree(root)
    except OSError:  # it holds files of the mapped users
        with contextlib.suppress(IsolationError, OSError):
            _run_in_user_namespace(lambda: _destroy_in_namespace(root), host=host)
    return not root.exists()


def verify_separation(
    root_value: str | os.PathLike[str] | None = None, keep: bool = False
) -> dict[str, Any]:
    """Run identity-separation checks in a fresh user namespace layout.

    "unverified" means that preflight found the host lacking. Any later problem is
    "failed", and a layout that could not be set up is removed, even with ``keep``.
    """
    if root_value is None:
        root = Path("/tmp") / f"hearth-isolation-verify-{os.getpid()}-{secrets.token_hex(4)}"
    else:
        root = _normalise_root(root_value)
        if root.exists():
            raise IsolationError(
                "verify-separation requires a new root path "
                f"(use destroy for existing roots): {root}"
            )
    try:
        check_root_ancestors(root)
        # Preflight before creating anything; failures are reported as unverified.
        host = require_host()
    except PrerequisiteError as exc:
        return {
            "status": "unverified",
            "mode": USERNS_MODE,
            "root": str(root),
            "reason": (
                "independent OS identity separation was not verified because the "
                f"unprivileged namespace mechanism is unavailable: {exc}"
            ),
            "real_host_accounts": "unverified (no privileged account provisioning used)",
            "scope": {
                "layout_and_connection_probes": "unverified",
                "real_handshake_authentication": "unverified",
            },
            "fake_listener": "not run",
        }
    created = False
    try:
        root.parent.mkdir(parents=True, exist_ok=True)
        os.mkdir(root, 0o700)  # fails if it exists by now, so what is removed below is ours
        created = True
        action = _with_root_check(lambda: _verify_layout_in_supervisor(root, keep), root)
        result, meta = _run_in_user_namespace(action, host=host)
        if result is None or "status" not in result:
            raise IsolationError(
                (result or {}).get("namespace_error")
                or f"the namespace child ended with status {meta['exit_code']} and no result"
            )
    except (IsolationError, OSError) as exc:
        return {
            "status": "failed",
            "mode": USERNS_MODE,
            "root": str(root),
            "reason": f"the separated layout could not be set up or checked: {exc}",
            "error": str(exc),
            "cleanup": {"removed": created and _remove_failed_layout(root, host)},
            "scope": {
                "layout_and_connection_probes": "failed",
                "real_handshake_authentication": "unverified",
            },
        }
    result.setdefault("mapping", {}).setdefault("uid_map", meta.get("uid_map", ""))
    result.setdefault("mapping", {}).setdefault("gid_map", meta.get("gid_map", ""))
    return result


def verify_separation_single_user(root_value: str | os.PathLike[str]) -> dict[str, Any]:
    root = _normalise_root(root_value)
    manifest = _load_manifest(root)
    if manifest.get("mode") != SINGLE_USER_MODE:
        raise IsolationError(
            f"root is {manifest.get('mode')!r}, not single-user layout"
        )
    return {
        "status": "unverified",
        "mode": SINGLE_USER_MODE,
        "isolation": "not isolated (shared UID)",
        "root": str(root),
        "reason": (
            "single-user/shared-UID layout runs every role "
            "under the same OS UID; shared-UID mode must be reported as unverified "
            "and not isolated, and never counted as passing identity separation. "
            "Use --mode userns-separated on a host with unprivileged user namespaces "
            "and delegated subordinate IDs."
        ),
        "real_host_accounts": "unverified (no privileged account provisioning used)",
        "scope": {
            "layout_and_connection_probes": "unverified",
            "real_handshake_authentication": "unverified",
        },
        "fake_listener": "not run",
    }


def destroy(root_value: str | os.PathLike[str]) -> dict[str, Any]:
    """Remove exactly the layout its manifest describes, once no role runs in it."""
    root = _normalise_root(root_value)
    if not root.exists():
        return {"status": "not_found", "root": str(root)}
    _load_manifest(root)  # refuse a foreign directory before touching its lock
    with layout_lock(root, exclusive=True):
        return _destroy_locked(root, _load_manifest(root))


def _destroy_locked(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    mode = manifest.get("mode")
    if mode == USERNS_MODE:
        action = _with_root_check(lambda: _destroy_in_namespace(root), root)
        result, _meta = _run_in_user_namespace(action)
        if result is None or not result.get("removed"):
            raise IsolationError(f"failed to remove {root}: {result}")
        return {"status": "removed", "root": str(root)}
    if mode != SINGLE_USER_MODE:
        raise IsolationError(f"unknown layout mode in manifest: {mode!r}")
    shutil.rmtree(root)
    return {"status": "removed", "root": str(root)}


def _destroy_in_namespace(root: Path) -> dict[str, Any]:
    if os.getuid() != 0:
        raise IsolationError("namespace bootstrap is not inner uid 0")
    if root.exists():
        shutil.rmtree(root)
    return {"removed": True, "root": str(root)}


def role_environment(root: Path, manifest: dict[str, Any], role: str) -> dict[str, str]:
    role = normalise_role(role)
    env = {
        "HEARTH_ISOLATION_ROOT": str(root),
        "HEARTH_ISOLATION_ROLE": role,
        "HEARTH_ISOLATION_MODE": str(manifest["mode"]),
        "HEARTH_DATA_DIR": str(manifest["data_dir"]),
        "HEARTH_RUNTIME_DIR": str(manifest["runtime_dir"]),
    }
    if role != "core":
        env["HEARTH_CORE_UID"] = str(manifest["roles"]["core"]["uid"])
    if role == "owner":
        env["HEARTH_OWNER_SOCKET"] = str(manifest["owner_socket"])
        env["HEARTH_OWNER_CREDENTIAL_FILE"] = str(manifest["owner_credential"])
    elif role in AGENTS:
        agent = manifest["agents"][role]
        env["HEARTH_AGENT_SOCKET"] = str(manifest["agent_socket"])
        env["HEARTH_AGENT_CREDENTIAL_FILE"] = str(agent["credential"])
    return env


def _clean_role_env(base: Mapping[str, str], extra: dict[str, str]) -> dict[str, str]:
    """Roles get nothing else from the launcher, whose environment may hold secrets."""
    kept = ("PATH", "LANG", "LC_ALL", "PYTHONUTF8", "TERM")
    return {**{key: base[key] for key in kept if key in base}, **extra}


def _forward_signals(pid: int) -> None:
    """Pass a stop request to the role, whose exit status is then reported."""

    def forward(number: int, _frame: object) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, number)

    for number in STOP_SIGNALS:
        signal.signal(number, forward)


def _run_in_own_pid_namespace(execute: Callable[[], None], wrapper: int) -> int:
    """Run a role below a PID 1 of its own and return its exit status.

    A process cannot leave a PID namespace, so when PID 1 ends, the kernel kills
    all descendants of the role, detached ones included, before anybody can see
    PID 1 as finished. PID 1 ends when the role does, and it is killed when its
    parent dies, which is killed in turn when the wrapper dies.
    """
    signal.pthread_sigmask(signal.SIG_BLOCK, STOP_SIGNALS)
    _set_pdeathsig()
    if os.getppid() != wrapper:
        return 1  # it died before its death could be signalled
    _unshare(CLONE_NEWPID)
    parent_alive, held_by_parent = os.pipe()
    init = os.fork()
    if init == 0:
        try:
            os.close(held_by_parent)
            _be_init(parent_alive, execute)
        except BaseException as exc:  # noqa: BLE001 - never return into the parent's code
            print(f"hearth-isolation: {type(exc).__name__}: {exc}", file=sys.stderr)
        finally:
            sys.stderr.flush()
            os._exit(1)
    os.close(parent_alive)
    _forward_signals(init)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, STOP_SIGNALS)
    return _status_to_exit(_waitpid(init))


def _be_init(parent_alive: int, execute: Callable[[], None]) -> None:
    _set_pdeathsig()
    if select.select([parent_alive], [], [], 0)[0]:
        return  # the parent died before its death could be signalled
    role = os.fork()
    if role == 0:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, STOP_SIGNALS)
        execute()
        os._exit(1)
    _forward_signals(role)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, STOP_SIGNALS)
    while True:
        pid, status = os.wait()  # also reaps what the role leaves behind
        if pid == role:
            os._exit(_status_to_exit(status))


def _close_descriptors_on_exec() -> None:
    """A role gets stdin, stdout and stderr, and nothing else the launcher has open."""
    for name in os.listdir("/proc/self/fd"):
        if int(name) > 2:
            with contextlib.suppress(OSError):  # the listing's own descriptor is closed
                os.set_inheritable(int(name), False)


def run_role(
    root_value: str | os.PathLike[str],
    role: str,
    argv: list[str],
    *,
    agent_name: str | None = None,
    on_started: Callable[[int], None] | None = None,
    stderr: int | None = None,
    host: Host | None = None,
) -> int:
    """Execute a command as one role, using the layout's isolation mode.

    SIGTERM and SIGINT are forwarded. ``stderr`` replaces the role's stderr. With
    separate users, the role starts in ``/`` with three descriptors, and all it
    started ends with it or with this process.
    """
    if not argv:
        raise IsolationError("run-role requires a command after --")
    root = _normalise_root(root_value)
    manifest = _load_manifest(root)
    role = normalise_role(role, agent_name)
    if role not in manifest["roles"]:
        raise IsolationError(f"role {role!r} is not provisioned in this layout")
    env = _clean_role_env(os.environ, role_environment(root, manifest, role))
    if manifest["mode"] == SINGLE_USER_MODE:
        if root.stat().st_mode & 0o077:
            # Single-user root is expected 0700; refuse surprising layouts.
            raise IsolationError("single-user root must be private (0700)")
        with layout_lock(root):
            completed = subprocess.run(argv, env=env, check=False)
        return completed.returncode
    if manifest["mode"] != USERNS_MODE:
        raise IsolationError(f"unsupported layout mode: {manifest['mode']!r}")
    host = host or require_host()
    _info, uid_range, gid_range = host
    expected_outer = {
        role_name: uid_range.start + ROLE_ID[role_name] - 1 for role_name in ROLES
    }
    recorded_outer = {
        role_name: int(manifest["roles"][role_name]["outer_uid"]) for role_name in ROLES
    }
    expected_gouter = {
        role_name: gid_range.start + ROLE_GID[role_name] - 1 for role_name in ROLES
    }
    recorded_gouter = {
        role_name: int(manifest["roles"][role_name]["outer_gid"]) for role_name in ROLES
    }
    expected_channel_outer = {
        channel: gid_range.start + CHANNEL_GID[channel] - 1
        for channel in CHANNEL_NAMES
    }
    recorded_channel_outer = {
        channel: int(manifest["channel_groups"][channel]["outer_gid"])
        for channel in CHANNEL_NAMES
    }
    if (
        expected_outer != recorded_outer
        or expected_gouter != recorded_gouter
        or expected_channel_outer != recorded_channel_outer
    ):
        raise IsolationError(
            "current subordinate ID mapping does not match this layout; prepare a new root"
        )

    def execute() -> None:
        _close_descriptors_on_exec()
        os.chdir("/")  # the launcher's directory may lie below one closed to the role
        _drop_privileges(role, manifest)
        _refuse_new_privileges()
        if stderr is not None:
            os.dup2(stderr, 2)
        try:
            os.execvpe(argv[0], argv, env)
        except FileNotFoundError:
            print(f"hearth-isolation: command not found: {argv[0]}", file=sys.stderr, flush=True)
            os._exit(127)
        except PermissionError:
            print(
                f"hearth-isolation: command not executable: {argv[0]}", file=sys.stderr, flush=True
            )
            os._exit(126)

    def started(pid: int) -> None:
        _forward_signals(pid)
        if on_started is not None:
            on_started(pid)

    wrapper = os.getpid()
    # A caller that lives on must get its own reactions back, and not go on signalling
    # a pid that may by then belong to somebody else.
    before = {number: signal.getsignal(number) for number in STOP_SIGNALS}
    try:
        with layout_lock(root):
            result, meta = _run_in_user_namespace(
                lambda: os._exit(_run_in_own_pid_namespace(execute, wrapper)),
                on_started=started,
                host=host,
            )
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    if result and "namespace_error" in result:
        raise IsolationError(result["namespace_error"])
    return int(meta.get("exit_code", 1))


def show_env(
    root_value: str | os.PathLike[str], role: str, agent_name: str | None = None
) -> dict[str, str]:
    root = _normalise_root(root_value)
    manifest = _load_manifest(root)
    role = normalise_role(role, agent_name)
    if role not in manifest["roles"]:
        raise IsolationError(f"role {role!r} is not provisioned in this layout")
    return role_environment(root, manifest, role)
