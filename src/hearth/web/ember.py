"""The gateway's side of docs/EMBER_IPC.md.

Ember gets the user's own words and conversation ids, and nothing else: no
memory the owner read, no credential, no session. What it answers is untrusted,
so only the known fields of each message and event are passed on.
"""

from __future__ import annotations

import os
import re
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

from ..client import peer_uid, within
from ..protocol import Message, ProtocolError, request
from ..wire import Disconnected, Wire
from .errors import TEXTS, WebError, from_ember, need

Json = dict[str, Any]

CONNECT_SECONDS = 3.0
# Longer than Ember waits for the core (25), so that its own answer arrives.
CALL_SECONDS = 30.0
HEALTH_SECONDS = 10.0  # Ember waits 5 for the model server and 3 for the core
RECHECK_SECONDS = 120.0  # nobody waits for it, and it reads every source there is
FIRST_SECONDS = 20.0  # until Ember says that it has taken a message
SCOPE_SECONDS = 2.0  # for a detail that may be missing, on an answer that is ready
EVENT_SECONDS = 1800.0  # another answer may be ahead in the queue
MAX_TEXT = 4000

_SOURCE = ("memory_id", "title", "version", "status")
_CONVERSATION = ("conversation_id", "title", "created_at", "updated_at", "busy")
_WRITES = ("conversation_create", "conversation_delete")
_EVENTS = {
    "status": ("status",),
    "tool_call": ("call_id", "tool", "state", "result_count", "error"),
    "delta": ("text",),
}


def _picked(raw: object, names: tuple[str, ...]) -> Json:
    if not isinstance(raw, dict) or not raw.keys() >= set(names):
        raise WebError("internal_error")
    return {name: raw[name] for name in names}


class Ember:
    def __init__(
        self, path: Path, uid: int, scope_of: Callable[[str], str | None], model_missing: bool
    ) -> None:
        self._path, self._uid = path, uid
        self._scope_of = scope_of
        self._model_missing = model_missing
        self._recheck_lock = threading.Lock()
        self._recheck_wanted = threading.Event()

    # -- transport ---------------------------------------------------------------------

    def _open(self) -> Wire:
        wire = Wire(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        try:
            wire.sock.settimeout(CONNECT_SECONDS)
            wire.sock.connect(str(self._path))
            if peer_uid(wire.sock) != self._uid:
                raise ProtocolError("not_ember")  # it must not see what the user wrote
            wire.send({"protocol": 1}, CONNECT_SECONDS)
            if wire.receive(CONNECT_SECONDS).get("ok") is not True:
                raise ProtocolError("handshake_refused")
        except (OSError, Disconnected, ProtocolError):
            wire.close()
            raise WebError("ember_unavailable") from None
        except BaseException:
            wire.close()
            raise
        return wire

    def call(self, method: str, seconds: float = CALL_SECONDS, **params: Any) -> Json:
        wire = self._open()
        lost = "outcome_unknown" if method in _WRITES else "ember_unavailable"
        try:
            wire.send(request("1", method, params), seconds)
            return _result(wire.receive(seconds))
        except (OSError, Disconnected, ProtocolError):
            raise WebError(lost) from None
        finally:
            wire.close()

    # -- what the browser asks for -------------------------------------------------------

    def status(self) -> tuple[Json, Json]:
        """The state of Ember and of the model behind it."""
        try:
            told = _picked(self.call("health", HEALTH_SECONDS)["model"], ("state", "name"))
        except (WebError, KeyError):
            return {"state": "unavailable"}, {"state": "unknown", "name": None}
        state = told["state"] if told["state"] in ("ok", "loading") else "unavailable"
        if state == "unavailable" and self._model_missing:
            state = "missing"
        name = told["name"] if isinstance(told["name"], str) else None
        return {"state": "ok"}, {"state": state, "name": name}

    def conversations(self, limit: int, cursor: str | None) -> Json:
        params: Json = {"limit": limit} if cursor is None else {"limit": limit, "cursor": cursor}
        page = _picked(self.call("conversation_list", **params), ("items", "next_cursor"))
        return {**page, "items": [_picked(item, _CONVERSATION) for item in page["items"]]}

    def create(self) -> Json:
        return _picked(self.call("conversation_create"), _CONVERSATION)

    def conversation(self, conversation_id: str, before: str | None) -> Json:
        """Ember counts in numbers. The browser gets and returns an opaque string."""
        params: Json = {"conversation_id": conversation_id}
        if before is not None:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", before):
                raise WebError("invalid_request")
            params["before"] = int(before)
        found = _picked(
            self.call("conversation_get", **params), (*_CONVERSATION, "messages", "before")
        )
        earlier = None if found["before"] is None else str(found["before"])
        with within(SCOPE_SECONDS):
            messages = [self._message(item) for item in found["messages"]]
        return {**found, "messages": messages, "before": earlier}

    def delete(self, conversation_id: str) -> None:
        self.call("conversation_delete", conversation_id=conversation_id)

    def cancel(self, conversation_id: str) -> Json:
        answer = self.call("cancel", conversation_id=conversation_id)
        return {"cancelled": answer.get("cancelled") is True}

    def recheck(self) -> None:
        """Have Ember look at its sources again. It is not told what has changed.

        If it cannot be reached, it does so before it next shows or uses an answer.
        Calls that come while one is under way are answered by one more.
        """
        self._recheck_wanted.set()
        while self._recheck_wanted.is_set() and self._recheck_lock.acquire(blocking=False):
            try:
                self._recheck_wanted.clear()
                with suppress(WebError):
                    self.call("recheck", RECHECK_SECONDS)
            finally:
                self._recheck_lock.release()

    def send(self, conversation_id: str, body: Json) -> Turn:
        need(body.keys() == {"text"} and isinstance(body["text"], str))
        need(body["text"].strip() and len(body["text"]) <= MAX_TEXT)
        wire = self._open()
        try:
            params = {"conversation_id": conversation_id, "text": body["text"]}
            wire.send(request("1", "send", params), FIRST_SECONDS)
            first = wire.receive(FIRST_SECONDS)
            if "event" not in first:
                _result(first)
                raise WebError("internal_error")
        except (OSError, Disconnected, ProtocolError):
            wire.close()
            raise WebError("outcome_unknown") from None  # it may have been stored
        except BaseException:
            wire.close()
            raise
        return Turn(wire, first, self._event)

    # -- shaping -----------------------------------------------------------------------

    def _sources(self, raw: list[object]) -> list[Json]:
        """The scope is only a label, so the core gets little time for it."""
        with within(SCOPE_SECONDS):
            sources = [_picked(item, _SOURCE) for item in raw]
            return [{**item, "scope": self._scope_of(str(item["memory_id"]))} for item in sources]

    def _message(self, raw: object) -> Json:
        base = _picked(raw, ("message_id", "role", "created_at", "withheld"))
        if base["withheld"] is not False:  # nothing else about it is passed on
            return {**base, "withheld": True, **_picked(raw, ("reason",))}
        if base["role"] == "user":
            return {**base, **_picked(raw, ("text",))}
        said = _picked(raw, ("text", "stop_reason", "sources"))
        return {**base, **said, "sources": self._sources(said["sources"])}

    def _event(self, name: object, data: object) -> tuple[str, Json] | None:
        """An event as documented, or None for one the browser would not know."""
        if name == "sources":
            found = _picked(data, ("sources",))["sources"]
            return "sources", {"sources": self._sources(found)}
        if name == "done":
            return "done", {"message": self._message(_picked(data, ("message",))["message"])}
        if name == "error":
            return _failure(from_ember(str(_picked(data, ("code",))["code"])))
        if isinstance(name, str) and name in _EVENTS:
            return name, _picked(data, _EVENTS[name])
        return None


class Turn:
    """One answer in progress. Iterating ends after ``done`` or ``error``."""

    def __init__(
        self,
        wire: Wire,
        first: Message,
        shape: Callable[[object, object], tuple[str, Json] | None],
    ) -> None:
        self._wire, self._first, self._shape = wire, first, shape
        self._lock = threading.Lock()
        self._closed = False

    def __iter__(self) -> Iterator[tuple[str, Json]]:
        frame = self._first
        try:
            while True:
                event = self._shape(frame.get("event"), frame.get("data"))
                if event is not None:
                    yield event
                    if event[0] in ("done", "error"):
                        return
                frame = self._wire.receive(EVENT_SECONDS)
        except (OSError, Disconnected, ProtocolError):
            yield _failure("ember_unavailable")
        except WebError as error:
            yield _failure(error.code)
        finally:
            with self._lock:
                self._closed = True
                self._wire.close()

    def hang_up(self) -> None:
        """Ends the turn from another thread. To Ember that means: cancel."""
        with self._lock:
            if not self._closed:
                with suppress(OSError):
                    self._wire.sock.shutdown(socket.SHUT_RDWR)


def _failure(code: str) -> tuple[str, Json]:
    return "error", {"code": code, "message": TEXTS[code]}


def _result(message: Message) -> Json:
    if message.get("ok") is True and isinstance(message.get("result"), dict):
        return dict(message["result"])
    error = message.get("error")
    raise WebError(from_ember(str(error.get("code")) if isinstance(error, dict) else ""))


def configured_uid(value: int | None) -> int:
    return os.geteuid() if value is None else value
