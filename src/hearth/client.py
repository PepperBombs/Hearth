"""A thin client's connection to the core.

It holds no content between calls, never opens the database and never repeats
a request by itself.
"""

from __future__ import annotations

import os
import select
import socket
import struct
from pathlib import Path

from .errors import HearthError
from .methods import METHODS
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


class CoreClient:
    """``core_uid`` is the user the core must run as; by default, this one."""

    def __init__(
        self, path: Path, channel: Channel, credential: str, core_uid: int | None = None
    ) -> None:
        self._path = path
        self._core_uid = os.geteuid() if core_uid is None else core_uid
        self._channel: Channel = channel
        self._credential = credential
        self._wire: Wire | None = None
        self._sequence = 0

    def is_connected(self) -> bool:
        return self._wire is not None and not has_ended(self._wire.sock)

    def connect(self) -> None:
        """Open a connection and authenticate it, unless one is still usable."""
        if self.is_connected():
            return
        self.close()
        wire = Wire(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        try:
            wire.sock.settimeout(CONNECT_SECONDS)
            wire.sock.connect(str(self._path))
            if peer_uid(wire.sock) != self._core_uid:
                raise ProtocolError("not_the_core")  # it must not see the credential
            wire.send(handshake(self._credential), CONNECT_SECONDS)
            parse_response(wire.receive(CONNECT_SECONDS), "")
        except (OSError, Disconnected, ProtocolError):
            wire.close()
            raise HearthError("unavailable") from None
        except BaseException:
            wire.close()
            raise
        self._wire = wire

    def call(self, method: str, params: Message, *, descriptor: int | None = None) -> Message:
        """Send one request. Raises only ``HearthError``.

        Once a write has begun to be sent, a lost connection means its outcome
        is unknown. The next call uses a new connection and a new handshake.
        """
        self._sequence += 1
        request_id = f"r{self._sequence}"
        message = request(request_id, method, params)
        try:
            encode_frame(message)
        except (ProtocolError, ValueError, TypeError, RecursionError):
            raise HearthError("invalid_request") from None
        self.connect()
        wire = self._wire
        assert wire is not None
        spec = METHODS[self._channel].get(method)
        lost = "outcome_unknown" if spec is not None and spec.writes else "unavailable"
        patience = CALL_SECONDS if descriptor is None else FILE_CALL_SECONDS
        try:
            wire.send(message, CALL_SECONDS, descriptor=descriptor)
            response = wire.receive(patience)
            if response.get("id") == "":  # the core refused the frame and hung up
                self.close()
                request_id = ""
            return parse_response(response, request_id)
        except (OSError, Disconnected, ProtocolError):
            self.close()
            raise HearthError(lost) from None
        except HearthError as error:
            if error.code == "unauthenticated":
                self.close()  # the core hangs up as well
            raise
        except BaseException:
            self.close()  # a late answer must not be taken for the next one
            raise

    def close(self) -> None:
        if self._wire is not None:
            self._wire.close()
            self._wire = None


def peer_uid(sock: socket.socket) -> int:
    """The other side's user, as the kernel recorded it."""
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return int(struct.unpack("3i", raw)[1])


def configured_core_uid() -> int | None:
    """``HEARTH_CORE_UID``, needed when the core runs as another user."""
    value = os.environ.get("HEARTH_CORE_UID")
    if value is None:
        return None
    if not (value.isascii() and value.isdigit()):
        raise ValueError("HEARTH_CORE_UID is not a uid")
    return int(value)


def has_ended(sock: socket.socket) -> bool:
    """Between calls the core sends nothing, so anything readable is the end."""
    poll = select.poll()
    poll.register(sock, select.POLLIN)
    return bool(poll.poll(0))
