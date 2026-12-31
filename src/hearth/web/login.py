"""Single-use login codes and the sessions they are exchanged for.

A code reaches the gateway as a digest in a private file, written by the same
user. Sessions live in memory only, so all of them end when the gateway does.
Time is measured with a clock that cannot be set back.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections.abc import Callable, Collection
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .errors import WebError

CODE_SECONDS = 600
IDLE_SECONDS = 2 * 3600
SESSION_SECONDS = 12 * 3600
MAX_SESSIONS = 16
MAX_TABS = 16
CODE_FILE = "login-code.json"
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # without I, L, O and U
_CODE_CHARS = 20  # 100 random bits, so guessing needs no further defence


def _now() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def utc_text(moment: datetime) -> str:
    """The core's own fixed-width format, so that times compare as text."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def private_directory(path: Path) -> None:
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.geteuid():
        raise OSError(f"{path} is not a directory of this user")
    if info.st_mode & 0o077:
        raise OSError(f"{path} must have mode 0700")


def issue_code(directory: Path) -> str:
    """Make a new code and forget any earlier one. The caller shows it once."""
    private_directory(directory)
    code = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_CHARS))
    record = {"sha256": digest(code), "expires_at": _now() + CODE_SECONDS}
    temporary = directory / f".{secrets.token_hex(8)}"
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        json.dump(record, handle)
    os.replace(temporary, directory / CODE_FILE)
    return "-".join(code[i : i + 4] for i in range(0, _CODE_CHARS, 4))


def discard_code(directory: Path) -> None:
    with suppress(FileNotFoundError):
        (directory / CODE_FILE).unlink()


@dataclass
class Session:
    expires_at: str  # shown to the user; the deadlines below decide
    ends: float
    idle_ends: float
    tabs: list[str] = field(default_factory=list)  # digests of the tabs' tokens, oldest first

    def knows(self, token: str) -> bool:
        given = digest(token)
        return any([hmac.compare_digest(given, known) for known in self.tabs])


class Sessions:
    """Sessions in memory. Each needs two secrets, and neither is of use alone.

    Browsers send a cookie to every port of a host, so any other local web service the
    owner opens receives it. The second one, a tab's token, is given only to the page
    that sent a login code, and is kept in storage the browser separates by port.
    """

    def __init__(self, directory: Path, clock: Callable[[], float] = _now) -> None:
        self._directory = directory
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}  # by the digest of the cookie

    def open(self, code: str, cookies: Collection[str] = ()) -> tuple[str, str, Session]:
        """Exchange a code, which works once, for a cookie value, a tab's token and a session.

        A further tab of a browser that is logged in joins its session, so the first
        one stays logged in. The cookie is replaced each time.
        """
        with self._lock:
            if not self._consume(code):
                raise WebError("login_code_rejected")
            now = self._clock()
            self._drop_ended(now)
            tabs: list[str] = []
            for earlier in cookies:
                if joined := self._sessions.pop(digest(earlier), None):
                    tabs += joined.tabs
            while len(self._sessions) >= MAX_SESSIONS:
                self._sessions.pop(next(iter(self._sessions)))
            cookie, token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            session = Session(
                utc_text(datetime.now(UTC) + timedelta(seconds=SESSION_SECONDS)),
                now + SESSION_SECONDS,
                now + IDLE_SECONDS,
                [*tabs[-(MAX_TABS - 1) :], digest(token)],
            )
            self._sessions[digest(cookie)] = session
            return cookie, token, session

    def find(self, cookies: Collection[str], token: str, *, active: bool) -> Session | None:
        """The session that has both the cookie and the token, or nothing.

        ``active`` restarts the idle time.
        """
        with self._lock:
            now = self._clock()
            self._drop_ended(now)
            for cookie in cookies:
                session = self._sessions.get(digest(cookie))
                if session is not None and session.knows(token):
                    if active:
                        session.idle_ends = now + IDLE_SECONDS
                    return session
            return None

    def close(self, session: Session) -> None:
        """End it for all its tabs."""
        with self._lock:
            for key, value in list(self._sessions.items()):
                if value is session:
                    del self._sessions[key]

    def _drop_ended(self, now: float) -> None:
        for key, session in list(self._sessions.items()):
            if now >= min(session.ends, session.idle_ends):
                del self._sessions[key]

    def _consume(self, code: str) -> bool:
        path = self._directory / CODE_FILE
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, encoding="ascii") as handle:
                info = os.fstat(handle.fileno())
                if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    return False
                record = json.loads(handle.read(1024))
            if self._clock() >= float(record["expires_at"]):
                path.unlink()
                return False
            given = digest("".join(code.split()).replace("-", "").upper())
            if not hmac.compare_digest(given, str(record["sha256"])):
                return False
            path.unlink()  # before anything is handed out
            return True
        except (OSError, ValueError, KeyError, TypeError):
            return False
