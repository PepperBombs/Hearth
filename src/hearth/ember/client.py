"""The gateway's side of Ember's socket."""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator
from pathlib import Path

from ..client import peer_uid
from ..errors import HearthError
from ..protocol import PROTOCOL_VERSION, Message, ProtocolError, parse_response, request
from ..wire import Disconnected, Wire

CONNECT_SECONDS = 5.0
CALL_SECONDS = 60.0
# Between two events: the model may read a long prompt, or another answer is ahead.
EVENT_SECONDS = 1800.0
EVENTS = ("status", "tool_call", "sources", "delta", "done", "error")


class EmberClient:
    """Every call uses its own connection, so calls may run in parallel threads.

    Raises only ``HearthError``; ``unavailable`` means that Ember was not reached.
    """

    def __init__(self, path: Path, ember_uid: int | None = None) -> None:
        self._path = path
        self._uid = os.geteuid() if ember_uid is None else ember_uid

    def call(self, method: str, params: Message | None = None) -> Message:
        wire = self._connect()
        try:
            wire.send(request("r1", method, params or {}), CALL_SECONDS)
            return parse_response(wire.receive(CALL_SECONDS), "r1")
        except (OSError, Disconnected, ProtocolError):
            raise HearthError("unavailable") from None
        finally:
            wire.close()

    def send(self, conversation_id: str, text: str) -> Iterator[tuple[str, Message]]:
        """Yield ``(event, data)`` up to ``done`` or ``error``.

        A refusal before the first event is raised at the first step. Closing the
        generator closes the connection, which cancels the answer.
        """
        wire = self._connect()
        try:
            params = {"conversation_id": conversation_id, "text": text}
            wire.send(request("r1", "send", params), CALL_SECONDS)
            while True:
                frame = wire.receive(EVENT_SECONDS)
                if "event" not in frame:
                    parse_response(frame, "r1")  # raises the refusal
                    raise ProtocolError("malformed_response")
                event, data = frame["event"], frame.get("data")
                if event not in EVENTS or not isinstance(data, dict):
                    raise ProtocolError("malformed_response")
                yield event, data
                if event in ("done", "error"):
                    return
        except (OSError, Disconnected, ProtocolError):
            raise HearthError("unavailable") from None
        finally:
            wire.close()

    def _connect(self) -> Wire:
        wire = Wire(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        try:
            wire.sock.settimeout(CONNECT_SECONDS)
            wire.sock.connect(str(self._path))
            if peer_uid(wire.sock) != self._uid:
                raise ProtocolError("not_ember")  # it must not see the user's words
            wire.send({"protocol": PROTOCOL_VERSION}, CONNECT_SECONDS)
            parse_response(wire.receive(CONNECT_SECONDS), "")
        except (OSError, Disconnected, ProtocolError):
            wire.close()
            raise HearthError("unavailable") from None
        except BaseException:
            wire.close()
            raise
        return wire
