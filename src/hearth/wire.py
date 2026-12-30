"""One framed Unix stream connection, used by both ends.

Reads never go past the current frame, so a descriptor always belongs to the
frame it arrived with.
"""

from __future__ import annotations

import os
import socket
import struct
import time
from contextlib import suppress

from .protocol import HEADER, Message, ProtocolError, decode_payload, encode_frame, frame_size

# Room for two descriptors: enough to notice that there is more than one. The
# kernel closes what does not fit and sets MSG_CTRUNC.
_ANCILLARY = socket.CMSG_SPACE(2 * struct.calcsize("i"))


class Disconnected(Exception):
    """The peer closed the connection."""


class Wire:
    def __init__(self, sock: socket.socket, *, accept_descriptors: bool = False) -> None:
        self.sock = sock
        self.descriptors: list[int] = []
        self._limit = 1 if accept_descriptors else 0

    def receive(self, timeout: float, *, idle: bool = False) -> Message:
        """Read one frame within ``timeout``, which starts now.

        With ``idle`` the wait for the first byte is unlimited and not counted.

        Received descriptors stay in ``descriptors`` until
        ``close_descriptors``. Any excess ends the read at once.
        """
        header = b""
        if idle:
            self.sock.settimeout(None)
            header = self._read(1)
        deadline = time.monotonic() + timeout
        header += self._read_exactly(HEADER.size - len(header), deadline)
        return decode_payload(self._read_exactly(frame_size(header), deadline))

    def send(self, message: Message, timeout: float, *, descriptor: int | None = None) -> None:
        frame = encode_frame(message)
        self.sock.settimeout(timeout)
        if descriptor is not None:
            sent = socket.send_fds(self.sock, [frame], [descriptor])
            frame = frame[sent:]
        self.sock.sendall(frame)

    def close_descriptors(self) -> None:
        while self.descriptors:
            with suppress(OSError):
                os.close(self.descriptors.pop())

    def close(self) -> None:
        self.close_descriptors()
        self.sock.close()

    def _read_exactly(self, size: int, deadline: float) -> bytes:
        data = bytearray()
        while len(data) < size:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            self.sock.settimeout(left)
            data += self._read(size - len(data))
        return bytes(data)

    def _read(self, size: int) -> bytes:
        data, ancillary, flags, _ = self.sock.recvmsg(size, _ANCILLARY, socket.MSG_CMSG_CLOEXEC)
        for level, kind, content in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                count = len(content) // struct.calcsize("i")
                self.descriptors += struct.unpack_from(f"{count}i", content)
        if flags & socket.MSG_CTRUNC or len(self.descriptors) > self._limit:
            self.close_descriptors()
            raise ProtocolError("descriptor_not_allowed")
        if not data:
            raise Disconnected
        return data
