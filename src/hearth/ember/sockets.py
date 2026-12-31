"""Listening Unix sockets of Ember and of the inference server.

A shared socket gets its group from a set-group-id directory, so the listener
need not belong to that group.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path


class SocketRefusal(Exception):
    """The socket must not be opened here. The text names paths, never data."""


def prepare(path: Path, shared: bool) -> int:
    """Check the directory, remove a stale socket and return the umask to bind with."""
    directory = path.parent
    if not shared:
        directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise SocketRefusal(f"{directory} must be a directory of the user running this")
    mode = stat.S_IMODE(info.st_mode)
    allowed = (0o2750, 0o2710) if shared else (0o700,)
    if mode not in allowed:
        names = " or ".join(f"{item:04o}" for item in allowed)
        raise SocketRefusal(f"{directory} must have mode {names}")
    try:
        old = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(old.st_mode) or old.st_uid != os.geteuid():
            raise SocketRefusal(f"{path} exists and is not a stale socket of this user")
        path.unlink()
    return 0o117 if shared else 0o177
