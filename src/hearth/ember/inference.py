"""Client of the local llama-server, over its Unix socket only."""

from __future__ import annotations

import http.client
import json
import os
import socket
import threading
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..client import peer_uid
from ..errors import HearthError
from ..protocol import Message

PROBE_SECONDS = 5.0
SILENCE_SECONDS = 300.0  # reading a long prompt sends nothing
MAX_EVENT_BYTES = 1_048_576


@dataclass
class Reply:
    """What one model call produced, filled while it is streamed."""

    text: str = ""
    calls: list[Message] = field(default_factory=list)
    finish: str | None = None
    timings: Message = field(default_factory=dict)


class _Connection(http.client.HTTPConnection):
    def __init__(self, path: Path, uid: int, timeout: float) -> None:
        super().__init__("inference", timeout=timeout)
        self._path, self._uid = path, uid

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._path))
        if peer_uid(self.sock) != self._uid:
            raise ConnectionError("not the inference server")  # it must not see the prompt


class Call:
    """One model call. ``abort`` may come from another thread and ends it at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self.aborted = False

    def abort(self) -> None:
        with self._lock:
            self.aborted = True
            if self._sock is not None:
                with suppress(OSError):
                    self._sock.shutdown(socket.SHUT_RDWR)

    def attach(self, sock: socket.socket | None) -> None:
        with self._lock:
            self._sock = sock
            if sock is not None and self.aborted:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)


class Inference:
    def __init__(self, path: Path, uid: int | None = None) -> None:
        self._path = path
        self._uid = os.geteuid() if uid is None else uid

    def state(self) -> str:
        """``ok``, ``loading`` or ``unavailable``."""
        connection = self._open(PROBE_SECONDS)
        try:
            connection.request("GET", "/health")
            return {200: "ok", 503: "loading"}.get(connection.getresponse().status, "unavailable")
        except (OSError, http.client.HTTPException):
            return "unavailable"
        finally:
            connection.close()

    def chat(
        self,
        messages: list[Message],
        tools: list[Message],
        may_call: bool,
        max_tokens: int,
        call: Call,
        reply: Reply,
    ) -> Iterator[str]:
        """Stream the text of one answer. ``reply`` is complete afterwards.

        If the call was aborted, the stream just ends early.
        """
        body: Message = {
            "messages": messages, "stream": True, "max_tokens": max_tokens,
            "temperature": 0.2, "cache_prompt": True, "tools": tools,
            "tool_choice": "auto" if may_call else "none",
        }  # fmt: skip
        parts: dict[int, Message] = {}
        try:
            for event in self._stream(body, call):
                reply.timings = event.get("timings", reply.timings)
                for choice in event.get("choices", []):
                    delta = choice.get("delta", {})
                    reply.finish = choice.get("finish_reason") or reply.finish
                    for piece in delta.get("tool_calls") or []:
                        part = parts.setdefault(piece["index"], {"name": "", "arguments": ""})
                        for key in part:
                            part[key] += piece.get("function", {}).get(key) or ""
                    if text := delta.get("content"):
                        reply.text += text
                        yield text
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            if not call.aborted:
                raise HearthError("model_unavailable") from None
        if reply.finish is None and not call.aborted:
            raise HearthError("model_unavailable")
        reply.calls = [parts[index] for index in sorted(parts)]

    def forget(self) -> None:
        """Drop the server's cached prompt, which may hold withdrawn content.

        The server has a single slot and no other prompt cache, so one request
        that must not reuse the cache replaces everything it kept.
        """
        body = {
            "messages": [{"role": "user", "content": "."}],
            "max_tokens": 1, "stream": True, "cache_prompt": False,
        }  # fmt: skip
        try:
            for _ in self._stream(body, Call()):
                pass
        except (OSError, http.client.HTTPException, ValueError):
            raise HearthError("model_unavailable") from None

    def _open(self, timeout: float) -> _Connection:
        return _Connection(self._path, self._uid, timeout)

    def _stream(self, body: Message, call: Call) -> Iterator[Any]:
        connection = self._open(SILENCE_SECONDS)
        try:
            connection.connect()
            call.attach(connection.sock)
            connection.request(
                "POST", "/v1/chat/completions", json.dumps(body).encode(),
                {"Content-Type": "application/json"},
            )  # fmt: skip
            response = connection.getresponse()
            if response.status == 400:
                raise HearthError("limit_exceeded")  # longer than the model's context
            if response.status != 200:
                raise http.client.HTTPException
            while line := response.readline(MAX_EVENT_BYTES):
                if line.startswith(b"data: ") and line.strip() != b"data: [DONE]":
                    event = json.loads(line[6:])
                    if "error" in event:
                        raise http.client.HTTPException
                    yield event
        finally:
            call.attach(None)
            connection.close()
