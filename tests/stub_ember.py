"""STUB of the Ember service, for unit tests of the gateway only.

It speaks docs/EMBER_IPC.md over a real Unix socket and answers from a script.
There is no model behind it, and nothing outside tests/ can start it.
"""

from __future__ import annotations

import os
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hearth.protocol import Message
from hearth.wire import Disconnected, Wire

NOW = "2026-12-30T20:00:00.000000Z"
CONVERSATION = "conv_" + "1" * 32
MARK = "[stub, not inference]"
Script = list[tuple[str, dict[str, Any]]]


def message(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "message_id": f"msg_{number:032x}", "role": "assistant", "created_at": NOW,
        "withheld": False, "text": MARK, "stop_reason": "complete", "sources": [], **changes,
    }  # fmt: skip


def withheld(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "message_id": f"msg_{number:032x}", "role": "assistant", "created_at": NOW,
        "withheld": True, "reason": "sources_withdrawn", **changes,
    }  # fmt: skip


class StubEmber:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.requests: list[Message] = []  # every frame the gateway sent
        self.messages: list[dict[str, Any]] = []
        self.before: int | None = None
        self.script: Script = [("done", {"message": message(1)})]
        self.failure: str | None = None
        self.model = {"state": "ok", "name": "stub"}
        self.release = threading.Event()  # a script step "wait" blocks until this is set
        self.hung_up = threading.Event()
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._listener.bind(str(path))
        self._listener.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._listener.close()
        self.path.unlink(missing_ok=True)

    def _accept(self) -> None:
        while True:
            try:
                sock, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(Wire(sock),), daemon=True).start()

    def _serve(self, wire: Wire) -> None:
        try:
            self.requests.append(wire.receive(5))
            wire.send({"id": "", "ok": True, "result": {"protocol": 1}}, 5)
            while True:
                asked = wire.receive(5, idle=True)
                self.requests.append(asked)
                self._answer(wire, asked)
        except (OSError, Disconnected):
            pass
        finally:
            wire.close()

    def _answer(self, wire: Wire, asked: Message) -> None:
        number, method = asked["id"], asked["method"]
        if self.failure is not None:
            error = {"code": self.failure, "message": "secret detail", "request_id": None}
            wire.send({"id": number, "ok": False, "error": error}, 5)
        elif method == "send":
            for name, data in self.script:
                if name == "wait":
                    self._wait(wire)
                elif name == "vanish":
                    raise Disconnected
                else:
                    wire.send({"id": number, "event": name, "data": data}, 5)
        else:
            wire.send({"id": number, "ok": True, "result": self._result(method)}, 5)

    def _wait(self, wire: Wire) -> None:
        """Until released, or until the gateway hangs up, which means cancel."""
        wire.sock.settimeout(0.05)
        while not self.release.is_set():
            try:
                if wire.sock.recv(1) == b"":
                    self.hung_up.set()
                    raise Disconnected
            except TimeoutError:
                continue

    def _result(self, method: str) -> dict[str, Any]:
        conversation = {
            "conversation_id": CONVERSATION, "title": "", "created_at": NOW, "updated_at": NOW,
            "busy": False, "internal": "not for the browser",
        }  # fmt: skip
        results: dict[str, Callable[[], dict[str, Any]]] = {
            "health": lambda: {"status": "ok", "model": self.model, "core": {"state": "ok"}},
            "conversation_list": lambda: {"items": [conversation], "next_cursor": None},
            "conversation_create": lambda: conversation,
            "conversation_get": lambda: {
                **conversation, "messages": self.messages, "before": self.before,
            },
            "conversation_delete": dict,
            "recheck": dict,
            "cancel": lambda: {"cancelled": True},
        }  # fmt: skip
        return results[method]()


UID = os.geteuid()
