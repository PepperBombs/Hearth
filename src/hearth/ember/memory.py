"""What Ember may know, read through the core's agent channel and never kept.

A ``Ref`` names what an answer depended on. Its content is fetched again
whenever it is needed, so the core decides every time.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

from ..client import within
from ..errors import HearthError
from ..matching import MAX_QUERY, lacking
from ..protocol import Message
from . import PURPOSE

__all__ = ["MAX_QUERY", "Core", "Memory", "MemoryReader", "Ref", "lacking"]

FIELDS = ("title", "body", "assertion_status")  # of model.FIELDS, what an answer needs
MAX_RESULTS = 4
MAX_LOOKUPS = 12  # core calls of one search
LIST_PAGE = 20
MAX_PAGES = 10
STATE_SECONDS = 3.0

_WORD = re.compile(r"[^\W_]+(?:[-.][^\W_]+)*")
_HAN = re.compile(r"[\u3400-\u9fff]{3,}")


class Core(Protocol):
    def call(self, method: str, params: Message) -> Message: ...

    def connect(self) -> None: ...

    def is_alive(self) -> bool: ...


@dataclass(frozen=True)
class Ref:
    """One memory version and the fields that were received."""

    memory_id: str
    version: int
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Memory:
    ref: Ref
    values: dict[str, str | None]

    def source(self) -> Message:
        """The browser's source object. The agent channel does not tell the scope."""
        return {
            "memory_id": self.ref.memory_id,
            "title": self.values.get("title"),
            "version": self.ref.version,
            "status": self.values.get("assertion_status"),
            "scope": None,
        }


def _params(ref: Ref) -> Message:
    return {
        "memory_id": ref.memory_id,
        "version": ref.version,
        "fields": list(ref.fields),
        "purpose": PURPOSE,
    }


class MemoryReader:
    def __init__(self, core: Core) -> None:
        self._core = core

    def state(self) -> str:
        """Asked now, because an open connection says nothing about a core that hangs."""
        try:
            with within(STATE_SECONDS):
                self._core.connect()
                if not self._core.is_alive():
                    return "unavailable"
        except HearthError as error:
            return "unauthenticated" if error.code == "unauthenticated" else "unavailable"
        return "ok"

    def read(self, ref: Ref) -> Memory | None:
        """The current content, or None once the core refuses it for good.

        Raises ``core_unavailable`` if the core did not decide.
        """
        found = self._call("memory_get", _params(ref))
        return None if found is None else Memory(ref, dict(found["fields"]))

    def stood(self, ref: Ref) -> bool:
        """Whether what the owner approved before the upgrade would still allow this source,
        whatever was approved since. Raises like ``read``."""
        try:
            self._core.call("memory_get", {**_params(ref), "before_upgrade": True})
        except HearthError as error:
            if error.code in ("approval_ended", "not_found"):
                return error.code == "approval_ended"
        raise HearthError("core_unavailable")

    def search(self, *queries: str) -> list[Memory]:
        """The best matches for the same words in one or more languages. The core matches
        exact text, so if no phrase finds anything they are tried word by word, and a
        Chinese word in pairs of characters."""
        phrases = [_WORD.findall(query[:MAX_QUERY]) for query in queries]
        phrases = [phrase for phrase in phrases if phrase]
        words = list(dict.fromkeys(word for phrase in phrases for word in phrase))
        scores: dict[tuple[str, int], int] = {}
        fields: dict[tuple[str, int], tuple[str, ...]] = {}
        lookups = 0

        def look_up(text: str, score: int) -> bool:
            nonlocal lookups
            if lookups == MAX_LOOKUPS:
                return False
            lookups += 1
            items = self._page("memory_search", {"query": text, "limit": LIST_PAGE})["items"]
            for item in items:
                key = (item["memory_id"], item["version"])
                scores[key] = scores.get(key, 0) + score
                seen = {"body" if name == "snippet" else name for name in item["fields"]}
                fields[key] = tuple(name for name in FIELDS if name in seen)
            return bool(items)

        if not any([look_up(" ".join(phrase), 1) for phrase in phrases]):
            tried = {phrase[0] for phrase in phrases if len(phrase) == 1}
            for word in words:
                if (word not in tried and look_up(word, len(word))) or not _HAN.search(word):
                    continue
                for run in _HAN.findall(word):
                    for start in range(len(run) - 1):
                        look_up(run[start : start + 2], 1)
        latest: dict[str, int] = {}
        for memory_id, version in scores:
            latest[memory_id] = max(version, latest.get(memory_id, 0))
        ranked = sorted(
            (key for key in scores if latest[key[0]] == key[1] and fields[key]),
            key=lambda key: -scores[key],
        )
        found = (self.read(Ref(*key, fields[key])) for key in ranked[:MAX_RESULTS])
        return [memory for memory in found if memory is not None]

    def outdated(self, refs: Collection[Ref]) -> set[Ref]:
        """Those with a newer version that Ember can read.

        The core does not tell an agent about newer versions it may not read.
        """
        if not refs:
            return set()
        newest: dict[str, int] = {}
        cursor = None
        for _ in range(MAX_PAGES):
            page = self._page(
                "memory_list", {"limit": LIST_PAGE, **({"cursor": cursor} if cursor else {})}
            )
            for item in page["items"]:
                newest[item["memory_id"]] = max(item["version"], newest.get(item["memory_id"], 0))
            cursor = page["next_cursor"]
            if cursor is None:
                break
        return {ref for ref in refs if newest.get(ref.memory_id, 0) > ref.version}

    def _page(self, method: str, params: Message) -> Message:
        found = self._call(method, {"purpose": PURPOSE, **params})
        if found is None:
            raise HearthError("core_unavailable")
        return found

    def _call(self, method: str, params: Message) -> Message | None:
        try:
            return self._core.call(method, params)
        except HearthError as error:
            if error.code in ("not_found", "approval_ended"):
                return None
            raise HearthError("core_unavailable") from None
