"""Ember's socket for the gateway. The contract is docs/EMBER_IPC.md."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from jsonschema import Draft202012Validator

from ..client import has_ended, peer_uid
from ..errors import HearthError
from ..protocol import (
    PROTOCOL_VERSION,
    Message,
    ProtocolError,
    Request,
    failure,
    parse_request,
    success,
)
from ..wire import Disconnected, Wire
from .agent import MAX_TEXT, Ember, report

MAX_CONNECTIONS = 16
HANDSHAKE_SECONDS = 5.0
FRAME_SECONDS = 5.0
WRITE_SECONDS = 10.0
SHUTDOWN_SECONDS = 10.0

_CONVERSATION = {"type": "string", "pattern": "^conv_[0-9a-f]{32}$"}


def _params(required: list[str], **properties: Any) -> Draft202012Validator:
    return Draft202012Validator(
        {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }
    )


METHODS = {
    "health": _params([]),
    "conversation_list": _params(
        [],
        cursor={"type": "string", "maxLength": 100},
        limit={"type": "integer", "minimum": 1, "maximum": 100},
    ),
    "conversation_create": _params([]),
    "conversation_get": _params(
        ["conversation_id"],
        conversation_id=_CONVERSATION,
        before={"type": "integer", "minimum": 1, "maximum": 2**62},
    ),
    "conversation_delete": _params(["conversation_id"], conversation_id=_CONVERSATION),
    "cancel": _params(["conversation_id"], conversation_id=_CONVERSATION),
    "recheck": _params([]),
    "send": _params(
        ["conversation_id", "text"],
        conversation_id=_CONVERSATION,
        text={"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
    ),
}


class EmberServer:
    def __init__(self, ember: Ember, listener: socket.socket, gateway_uid: int) -> None:
        self._ember = ember
        self._listener = listener
        self._gateway_uid = gateway_uid
        self._stopping = threading.Event()
        self._registry = threading.Lock()
        self._connections: set[socket.socket] = set()

    def run(self, ready: Callable[[], None]) -> bool:
        """Serve until ``stop``. False if a thread had to be abandoned."""
        self._listener.settimeout(0.25)
        ready()
        while not self._stopping.is_set():
            try:
                sock, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                time.sleep(0.05)
                continue
            self._accept(sock)
        return self._drain()

    def stop(self) -> None:
        self._stopping.set()

    def _accept(self, sock: socket.socket) -> None:
        with self._registry:
            welcome = len(self._connections) < MAX_CONNECTIONS
            if welcome:
                self._connections.add(sock)
        if not welcome:
            sock.close()
            return
        threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _drain(self) -> bool:
        self._listener.close()
        with self._registry:
            for sock in self._connections:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RD)
        deadline = time.monotonic() + SHUTDOWN_SECONDS
        while time.monotonic() < deadline:
            self._ember.stop()
            with self._registry:
                if not self._connections:
                    return True
            time.sleep(0.05)
        return False

    def _serve(self, sock: socket.socket) -> None:
        wire = Wire(sock)
        try:
            if peer_uid(sock) != self._gateway_uid:
                return
            hello = wire.receive(HANDSHAKE_SECONDS)
            if hello != {"protocol": PROTOCOL_VERSION} or hello["protocol"] is True:
                wire.send(failure("", HearthError("invalid_request")), WRITE_SECONDS)
                return
            wire.send(success("", {"protocol": PROTOCOL_VERSION}), WRITE_SECONDS)
            while not self._stopping.is_set():
                self._answer(wire, parse_request(wire.receive(FRAME_SECONDS, idle=True)))
        except (OSError, Disconnected, ProtocolError):
            pass
        except Exception as error:  # noqa: BLE001 - details could contain content
            report(error)
        finally:
            wire.close()
            with self._registry:
                self._connections.discard(sock)

    def _answer(self, wire: Wire, request: Request) -> None:
        try:
            validator = METHODS.get(request.method)
            if validator is None or not validator.is_valid(request.params):
                raise HearthError("invalid_request")
            if request.method == "send":
                self._send(wire, request)
                return
            response = success(request.id, getattr(self._ember, request.method)(**request.params))
        except HearthError as error:
            response = failure(request.id, error)
        except Exception as error:  # noqa: BLE001 - details could contain content
            report(error)
            response = failure(request.id, HearthError("internal_error"))
        wire.send(response, WRITE_SECONDS)

    def _send(self, wire: Wire, request: Request) -> None:
        lost = threading.Event()

        def emit(event: str, data: Message) -> None:
            if not lost.is_set():
                try:
                    wire.send({"id": request.id, "event": event, "data": data}, WRITE_SECONDS)
                except OSError:
                    lost.set()

        def gone() -> bool:
            # During an answer the gateway sends nothing, so anything readable is its end.
            return lost.is_set() or has_ended(wire.sock)

        self._ember.send(request.params["conversation_id"], request.params["text"], emit, gone)
        if lost.is_set():
            raise Disconnected
