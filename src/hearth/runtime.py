"""The core's locks, runtime directories and listening sockets.

A socket is always created with mode 0600 inside a directory that is already
restricted. A group gets access only after the socket belongs to it.
"""

from __future__ import annotations

import fcntl
import os
import socket
import stat
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from .protocol import Channel

DATABASE_NAME = "hearth.db"
LOCK_NAME = "core.lock"


class RuntimeRefusal(Exception):
    """The core must not start like this. The text names paths, never data."""


@dataclass(frozen=True)
class ChannelAccess:
    """Who may reach a socket. Without ``gid`` only the core's own user can."""

    uids: frozenset[int]
    gid: int | None = None


def acquire_lock(directory: Path) -> int:
    """Take the exclusive lock of a directory. It lasts until the process ends."""
    path = directory / LOCK_NAME
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as error:
        raise RuntimeRefusal(f"cannot open lock file {path}: {error.strerror}") from None
    info = os.fstat(fd)
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise RuntimeRefusal(f"lock file {path} is not a regular file of this user")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise RuntimeRefusal(f"another core is using {directory}") from None
    except RuntimeRefusal:
        os.close(fd)
        raise
    return fd


def check_data_directory(path: Path, unmapped: Collection[Path] = ()) -> None:
    _check_ancestors(path.resolve(), unmapped)
    if _own_directory(path).st_mode & 0o022:
        raise RuntimeRefusal(f"{path} must not be writable by group or others")


def prepare_runtime(
    runtime: Path,
    data: Path,
    access: Mapping[Channel, ChannelAccess],
    unmapped: Collection[Path] = (),
) -> None:
    """Check the directories, creating missing ones only for single-user use."""
    inside, outside = runtime.resolve(), data.resolve()
    if inside.is_relative_to(outside) or outside.is_relative_to(inside):
        raise RuntimeRefusal("the runtime and data directories must not contain each other")
    _check_ancestors(inside, unmapped)
    shared = any(channel.gid is not None for channel in access.values())
    if not shared:
        _create_private(runtime)
    if _own_directory(runtime).st_mode & 0o022:
        raise RuntimeRefusal(f"{runtime} must not be writable by group or others")
    for name, channel in access.items():
        directory = runtime / name
        if channel.gid is None:
            _create_private(directory)
        info = _own_directory(directory)
        if channel.gid is None:
            if info.st_mode & 0o077:
                raise RuntimeRefusal(f"{directory} must have mode 0700")
        elif info.st_gid != channel.gid or stat.S_IMODE(info.st_mode) & 0o777 not in (0o710, 0o750):
            raise RuntimeRefusal(f"{directory} must have mode 0710 or 0750 and group {channel.gid}")


def listen(runtime: Path, name: str, access: ChannelAccess, backlog: int) -> socket.socket:
    """Bind ``<runtime>/<name>/<name>.sock``. Needs the lock and checked directories."""
    path = runtime / name / f"{name}.sock"
    _remove_stale(path)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        previous = os.umask(0o177)
        try:
            listener.bind(str(path))
        finally:
            os.umask(previous)
        if stat.S_IMODE(path.lstat().st_mode) != 0o600:
            raise RuntimeRefusal(f"{path} was not created with mode 0600")
        if access.gid is not None:
            os.chown(path, -1, access.gid, follow_symlinks=False)
            os.chmod(path, 0o660)
        listener.listen(backlog)
        listener.setblocking(False)
    except OSError as error:
        listener.close()
        raise RuntimeRefusal(f"cannot listen on {path}: {error.strerror or error}") from None
    except RuntimeRefusal:
        listener.close()
        raise
    return listener


def _remove_stale(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
        raise RuntimeRefusal(f"{path} exists and is not a stale socket of this user")
    path.unlink()


def _create_private(path: Path) -> None:
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    except OSError as error:
        raise RuntimeRefusal(f"cannot create {path}: {error.strerror}") from None


def _own_directory(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError as error:
        raise RuntimeRefusal(f"cannot inspect {path}: {error.strerror}") from None
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeRefusal(f"{path} is not a directory (links are not followed)")
    if info.st_uid != os.geteuid():
        raise RuntimeRefusal(f"{path} is not owned by the user running the core")
    return info


def _check_ancestors(path: Path, unmapped: Collection[Path]) -> None:
    """Nobody else may be able to swap a checked directory for another one.

    In a user namespace every owner without a mapping, the host's root included,
    shows up as the overflow uid. That proves nothing, so such directories are
    accepted only if the administrator checked and named them in ``unmapped``.
    """
    for parent in path.parents:
        try:
            info = parent.stat()
        except OSError as error:
            raise RuntimeRefusal(f"cannot inspect {parent}: {error.strerror}") from None
        by_root = info.st_uid == 0 or (parent in unmapped and info.st_uid == _overflow_uid())
        # In a sticky directory such as /tmp, others cannot rename what is ours.
        sticky = bool(info.st_mode & stat.S_ISVTX) and by_root
        replaceable = info.st_mode & 0o022 and not sticky
        if replaceable or not (by_root or info.st_uid == os.geteuid()):
            raise RuntimeRefusal(
                f"{parent}, above a directory of the core, can be changed by others"
            )


def _overflow_uid() -> int | None:
    try:
        return int(Path("/proc/sys/kernel/overflowuid").read_text())
    except (OSError, ValueError):
        return None
