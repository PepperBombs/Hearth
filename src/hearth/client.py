"""A thin client's connection to the core.

It holds no content between calls, never opens the database and never repeats
a request by itself. Every wait for the core is limited, and a core that is silent
is told apart from one that is only slow: see ``Pulse``.
"""

from __future__ import annotations

import os
import select
import socket
import struct
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .errors import HearthError
from .methods import METHODS
from .model import MAX_UID
from .protocol import (
    Channel,
    Message,
    ProtocolError,
    encode_frame,
    handshake,
    parse_response,
    request,
)
from .wire import Disconnected, Wire

CONNECT_SECONDS = 20.0  # longer than the core waits for its own gate
CALL_SECONDS = 60.0
FILE_CALL_SECONDS = 600.0
# How long a core that runs may take to hang up on a caller that has nothing to say.
# On four busy processors the longest was 0.06 seconds.
SILENCE_SECONDS = 3.0

_until: ContextVar[float] = ContextVar("until", default=float("inf"))


@contextmanager
def until(moment: float) -> Iterator[None]:
    """Core calls of this thread end by ``moment``, on the monotonic clock."""
    token = _until.set(moment)
    try:
        yield
    finally:
        _until.reset(token)


@contextmanager
def within(seconds: float) -> Iterator[None]:
    """The same from now on. An outer limit that ends earlier stays."""
    with until(min(_until.get(), time.monotonic() + seconds)):
        yield


def _deadline(seconds: float) -> float:
    return min(_until.get(), time.monotonic() + seconds)


class Pulse:
    """Whether the core runs at all, without a credential, a request or an audit entry.

    A connection that is closed for writing at once has nothing to say, and a core that
    runs hangs up. One that is stopped does not. This connection is then kept and waited
    for the next time, so any number of checks leaves only one behind.

    A core that does not serve this user says so before it reads anything, and audits it.
    That is kept in ``refusal``, so that nobody has to be refused a second time.
    """

    def __init__(self, path: Path, core_uid: int) -> None:
        self._path, self._core_uid = path, core_uid
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._failed = float("-inf")
        self.news = threading.Condition()  # told when a check finds that the core does not run
        self.refusal: Message | None = None
        self.other_user = False  # whether somebody else than the core's user listens there

    def failed_since(self, asked: float) -> bool:
        return self._failed >= asked

    def check(self, deadline: float, asked: float) -> bool:
        """A failure that was found after ``asked`` answers this caller as well."""
        now = time.monotonic()
        patient = deadline - now >= SILENCE_SECONDS * 0.9
        deadline = min(deadline, now + SILENCE_SECONDS)
        if not self._lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            return False
        try:
            if self.failed_since(asked):
                return False
            alive = self._ask(deadline)
            if not alive and patient:  # who had less time cannot tell for others
                with self.news:
                    self._failed = time.monotonic()
                    self.news.notify_all()
            return alive
        finally:
            self._lock.release()

    def _ask(self, deadline: float) -> bool:
        if self._sock is not None and _readable(self._sock, 0):
            self._drop()  # answered long ago, which says nothing about now
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self._sock.settimeout(SILENCE_SECONDS)
                self._sock.connect(str(self._path))
                self.other_user = peer_uid(self._sock) != self._core_uid
                if self.other_user:
                    raise ConnectionError("not the core")
                self._sock.shutdown(socket.SHUT_WR)
            if not _readable(self._sock, deadline - time.monotonic()):
                return False
            self.refusal = None
            try:
                self.refusal = Wire(self._sock).receive(_left(deadline))
            except Disconnected:
                pass
        except (OSError, ProtocolError):
            self._drop()
            return False
        self._drop()
        return True

    def _drop(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None


class CoreClient:
    """``core_uid`` is the user the core must run as; by default, this one.

    Threads may share it. Their calls take turns, and the wait for one counts as well.
    Turns have no order: a later call may get one first. So a caller that waits is told at
    once when the core is found not to run, and does not wait for a turn to learn it.
    """

    def __init__(
        self, path: Path, channel: Channel, credential: str, core_uid: int | None = None
    ) -> None:
        self._path = path
        self._core_uid = os.geteuid() if core_uid is None else core_uid
        self._channel: Channel = channel
        self._credential = credential
        self._wire: Wire | None = None
        self._sequence = 0
        self._pulse = Pulse(path, self._core_uid)
        self._taken = False  # whether somebody has the turn; guarded by the pulse's news
        self._waiting_since: float | None = None

    def is_connected(self) -> bool:
        wire = self._wire
        try:
            return wire is not None and not has_ended(wire.sock)
        except ValueError:  # another thread has just closed it
            return False

    def is_alive(self) -> bool:
        """Whether the core runs, asked now and answered within ``SILENCE_SECONDS``."""
        return self._pulse.check(_deadline(SILENCE_SECONDS), time.monotonic())

    def met_other_user(self) -> bool:
        """Whether the last attempt found another user behind the socket than the core's."""
        return self._pulse.other_user

    def waiting(self) -> float:
        """For how many seconds the call under way has been without an answer."""
        since = self._waiting_since
        return 0.0 if since is None else time.monotonic() - since

    def connect(self) -> None:
        """Open a connection and authenticate it, unless one is still usable."""
        asked = time.monotonic()
        with self._my_turn(_deadline(CONNECT_SECONDS), asked):
            self._connect(asked)

    def call(self, method: str, params: Message, *, descriptor: int | None = None) -> Message:
        """Send one request. Raises only ``HearthError``.

        Once a write has begun to be sent, a lost connection means its outcome
        is unknown. The next call uses a new connection and a new handshake.
        """
        asked = time.monotonic()
        spec = METHODS[self._channel].get(method)
        lost = "outcome_unknown" if spec is not None and spec.writes else "unavailable"
        patience = CALL_SECONDS if descriptor is None else FILE_CALL_SECONDS
        with self._my_turn(_deadline(patience), asked):
            self._sequence += 1
            request_id = f"r{self._sequence}"
            message = request(request_id, method, params)
            try:
                encode_frame(message)
            except (ProtocolError, ValueError, TypeError, RecursionError):
                raise HearthError("invalid_request") from None
            opened = self._connect(asked)
            wire, deadline = self._wire, _deadline(patience)
            # Nothing is sent to a core that does not run, so a write certainly did not happen.
            alive = opened or self._pulse.check(deadline, asked)
            if wire is None or not alive or time.monotonic() >= deadline:
                raise HearthError("unavailable")
            try:
                wire.send(message, _left(deadline), descriptor=descriptor)
                response = self._receive(wire, deadline)
                if response.get("id") == "":  # the core refused the frame and hung up
                    self.close()
                    request_id = ""
                return parse_response(response, request_id)
            except (OSError, Disconnected, ProtocolError):
                self.close()  # a late answer must not be taken for the next one
                raise HearthError(lost) from None
            except HearthError as error:
                if error.code == "unauthenticated":
                    self.close()  # the core hangs up as well
                raise
            except BaseException:
                self.close()
                raise

    def close(self) -> None:
        wire, self._wire = self._wire, None
        if wire is not None:
            wire.close()

    @contextmanager
    def _my_turn(self, deadline: float, asked: float) -> Iterator[None]:
        pulse = self._pulse
        with pulse.news:
            pulse.news.wait_for(
                lambda: not self._taken or pulse.failed_since(asked),
                max(0.0, deadline - time.monotonic()),
            )
            if self._taken or pulse.failed_since(asked):
                raise HearthError("unavailable")  # nothing was sent
            self._taken = True
        try:
            yield
        finally:
            with pulse.news:
                self._taken = False
                pulse.news.notify_all()

    def _connect(self, asked: float) -> bool:
        """Whether a new connection was made."""
        if self.is_connected():
            return False
        self.close()
        deadline = _deadline(CONNECT_SECONDS)
        if not self._pulse.check(deadline, asked):
            raise HearthError("unavailable")
        if (refusal := self._pulse.refusal) is not None:
            try:
                parse_response(refusal, "")
            except ProtocolError:
                pass
            raise HearthError("unavailable")  # if it was not a refusal, it is not a core
        wire = Wire(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        try:
            wire.sock.settimeout(_left(deadline))
            wire.sock.connect(str(self._path))
            if peer_uid(wire.sock) != self._core_uid:
                raise ProtocolError("not_the_core")  # it must not see the credential
            wire.send(handshake(self._credential), _left(deadline))
            parse_response(self._receive(wire, deadline), "")
        except (OSError, Disconnected, ProtocolError):
            wire.close()
            raise HearthError("unavailable") from None
        except BaseException:
            wire.close()
            raise
        self._wire = wire
        return True

    def _receive(self, wire: Wire, deadline: float) -> Message:
        """Until the deadline if the core is slow, but not if it does not run."""
        self._waiting_since = time.monotonic()
        try:
            while not _readable(wire.sock, min(SILENCE_SECONDS, _left(deadline))):
                alive = self._pulse.check(deadline, time.monotonic())
                if not alive and not _readable(wire.sock, 0):
                    raise TimeoutError
            return wire.receive(_left(deadline))
        finally:
            self._waiting_since = None


def _left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


def _readable(sock: socket.socket, seconds: float) -> bool:
    poll = select.poll()
    poll.register(sock, select.POLLIN)
    return bool(poll.poll(max(0.0, seconds) * 1000))


def peer_uid(sock: socket.socket) -> int:
    """The other side's user, as the kernel recorded it."""
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return int(struct.unpack("3i", raw)[1])


def configured_core_uid() -> int | None:
    """``HEARTH_CORE_UID``, needed when the core runs as another user."""
    value = os.environ.get("HEARTH_CORE_UID")
    if value is None:
        return None
    if not (value.isascii() and value.isdigit() and len(value) <= 10 and int(value) <= MAX_UID):
        raise ValueError("HEARTH_CORE_UID is not a uid")
    return int(value)


def has_ended(sock: socket.socket) -> bool:
    """Between calls the core sends nothing, so anything readable is the end."""
    return _readable(sock, 0)
