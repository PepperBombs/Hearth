"""A real core with Ember registered in it, and a STUB in place of the model.

``StubModel`` replays what a test scripted. It is not inference, lives only in the
tests and cannot be reached from any command of Hearth.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from hearth.ember import PROVIDER, PURPOSE
from hearth.ember.agent import Ember, Limits
from hearth.ember.inference import Call, Inference, Reply
from hearth.ember.memory import MemoryReader
from hearth.ember.store import Store
from hearth.protocol import Message
from tests.harness import Site

SECRET = "staghorn fern 73"
FACT = f"The internal codename of the Ivy project is {SECRET}"
ANSWER = f"The codename is {SECRET}."
FIELDS = ["title", "body", "assertion_status"]

Step = Any  # text, a search, or a function called with the stub's Call


def search(english: str, name: str = "memory_search", chinese: str = "") -> Message:
    words = {"english": english, "chinese": chinese}
    return {"name": name, "arguments": json.dumps(words, ensure_ascii=False)}


class StubModel(Inference):
    """A scripted stand-in for the model. Records every prompt it is given."""

    def __init__(self) -> None:
        super().__init__(Path("/nonexistent.sock"))
        self.script: list[Step] = []
        self.log: list[str | list[Message]] = []  # "forget" or a prompt
        self.may_call: list[bool] = []
        self.now = "ok"

    @property
    def prompts(self) -> list[str]:
        return [json.dumps(x, ensure_ascii=False) for x in self.log if x != "forget"]

    def state(self) -> str:
        return self.now

    def forget(self) -> None:
        self.log.append("forget")

    def chat(
        self, messages: list[Message], tools: list[Message], may_call: bool, max_tokens: int,
        call: Call, reply: Reply,
    ) -> Iterator[str]:  # fmt: skip
        self.log.append(json.loads(json.dumps(messages)))
        self.may_call.append(may_call)
        step = self.script.pop(0)
        pieces = step(call) if callable(step) else [step]
        for piece in pieces:
            if call.aborted:
                return
            if isinstance(piece, dict):
                reply.calls.append(piece)
            else:
                reply.text += piece
                yield piece
        reply.finish = "stop"


class EmberSite(Site):
    """Ember reads one synthetic fact by default."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.state = root / "ember"
        self.state.mkdir(mode=0o700)
        self.owner.call("purpose_add", {"purpose": PURPOSE})
        self.owner.call("provider_add", {"recipient": PROVIDER})
        made = self.owner.call("agent_add", {"name": "ember", "model_provider": PROVIDER})
        self.ember_id, self.ember_token = made["agent_id"], made["token"]
        self.fact = self.remember("Ivy codename", FACT)
        self.model = StubModel()
        self.open()

    def open(self, **limits: Any) -> None:
        self.store = Store(self.state)
        reader = MemoryReader(self.client("agent", self.ember_token))
        limits = {"recheck_seconds": 0.1, **limits}
        self.ember = Ember(self.store, reader, self.model, Limits(**limits))

    def reopen(self, **limits: Any) -> None:
        """What a restart of Ember does: only its files survive."""
        self.store.close()
        self.open(**limits)

    def remember(self, title: str, body: str) -> str:
        added = self.owner.call("memory_add", self.memory(title=title, body=body))
        return str(added["memory_id"])

    def allow(self, memory_id: str = "", *actions: str, **changes: Any) -> list[str]:
        """Approve reading by Ember and disclosure to the model behind it."""
        recipients = {"read": f"agent:{self.ember_id}", "disclose": PROVIDER}
        return [
            self.grant_one(**{
                "agent_id": self.ember_id, "memory_id": memory_id or self.fact, "version": 1,
                "fields": FIELDS, "purpose": PURPOSE, "action": action,
                "recipient": recipients[action], **changes,
            })
            for action in actions or ("read", "disclose")
        ]  # fmt: skip

    def revoke(self, grants: list[str]) -> None:
        for grant in grants:
            self.owner.call("grant_revoke", {"grant_id": grant})

    def conversation(self) -> str:
        return str(self.ember.conversation_create()["conversation_id"])

    def say(
        self, conversation: str, text: str, *script: Step,
        on: Callable[[str, Message], None] | None = None,
        gone: Callable[[], bool] = lambda: False,
    ) -> list[tuple[str, Message]]:  # fmt: skip
        self.model.script = list(script)
        events: list[tuple[str, Message]] = []

        def emit(event: str, data: Message) -> None:
            events.append((event, data))
            if on is not None:
                on(event, data)

        self.ember.send(conversation, text, emit, gone)
        return events

    def ask(self, conversation: str) -> Message:
        """The usual turn: one search, then an answer that repeats the fact."""
        events = self.say(
            conversation, "What is the codename?", lambda _: [search("codename")], ANSWER
        )
        assert events[-1][0] == "done", events[-1]
        message: Message = events[-1][1]["message"]
        return message

    def messages(self, conversation: str) -> list[Message]:
        found: list[Message] = self.ember.conversation_get(conversation)["messages"]
        return found

    def bytes_on_disk(self) -> bytes:
        return b"".join(path.read_bytes() for path in self.state.iterdir())


def blocked(call: Call, release: threading.Event, *pieces: str) -> Iterator[str]:
    """Stream pieces, then wait like a slow model until aborted or released."""
    yield from pieces
    while not call.aborted and not release.wait(0.01):
        pass
