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
from ..protocol import Message
from . import PURPOSE

FIELDS = ("title", "body", "assertion_status")  # of model.FIELDS, what an answer needs
MAX_QUERY = 100
MAX_RESULTS = 4
MAX_LOOKUPS = 12  # core calls of one search
LIST_PAGE = 20
MAX_PAGES = 10
STATE_SECONDS = 3.0

_WORD = re.compile(r"[^\W_]+(?:[-.][^\W_]+)*")
_HAN = re.compile(r"[\u3400-\u9fff]{3,}")
_HAN_SIGN = re.compile(r"[\u3400-\u9fff]")
# What is compared: a run of Chinese, or a whole word of another script with its inner signs.
_PART = re.compile(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+(?:[-.'’][^\W_\u3400-\u9fff]+)*")
_VOWELS = re.compile("[aeiouy]+")
_SHORT = re.compile("[^aeiouy]*[aeiouy][^aeiouywx]")  # plan, stop: doubles its last letter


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


def lacking(queries: Collection[str], text: str) -> list[str]:
    """The searched words that a text does not contain.

    The search also returns memories that match only in part, and this tells which part
    is missing. The queries say the same in several languages, so only the one that fits
    the text best counts. A Chinese word is not delimited, so it is covered piece by piece.
    Any other word must be there as a whole, at most with another ordinary English ending:
    names that begin alike are different names.
    """
    known = set(_parts(text))
    best: tuple[float, list[str]] | None = None
    for query in queries:
        parts = _parts(query[:MAX_QUERY])
        missing = [piece for part in parts for piece in _uncovered(part, text, known)]
        size = sum(map(len, parts))
        if size:
            share = sum(map(len, missing)) / size
            best = min(best or (share, missing), (share, missing), key=lambda found: found[0])
    return list(dict.fromkeys(best[1])) if best else []


def _parts(text: str) -> list[str]:
    return [re.sub("['’][sS]$", "", part) for part in _PART.findall(text)]


def _uncovered(part: str, text: str, known: Collection[str]) -> list[str]:
    if not _HAN_SIGN.match(part):
        return [] if any(_same_word(part, word) for word in known) else [part]
    if part in text:
        return []
    covered = [False] * len(part)
    for start in range(len(part) - 1):
        if part[start : start + 2] in text:
            covered[start] = covered[start + 1] = True
    masked = "".join(" " if one else sign for sign, one in zip(part, covered, strict=True))
    return masked.split()


def _same_word(one: str, other: str) -> bool:
    """Equal, or the same English word with another ending. Two capitalised words may both
    be names, and then Roberts is not the plural of Robert."""
    first, second = one.casefold(), other.casefold()
    if first == second:
        return True
    if one[0].isupper() and other[0].isupper():
        return False
    return first[0] == second[0] and not _bases(first).isdisjoint(_bases(second))


def _bases(word: str) -> set[str]:
    """The word, and every word that it is a regular plural, -ed or -ing form of."""
    if not (word.isascii() and word.isalpha()):
        return {word}
    shorter = (word[:-cut] + end for cut in range(1, 5) for end in ("", "e", "y", "ie"))
    return {word, *(base for base in shorter if word in _inflected(base))}


def _inflected(base: str) -> set[str]:
    if len(base) < 3 or not _VOWELS.search(base):
        return set()
    if base.endswith("e"):
        forms = {base + "s"}
        if not base.endswith("ee") or len(_VOWELS.findall(base)) > 1:  # not feed from fee
            forms.add(base + "d")
        if base.endswith("ie"):
            return forms | {base[:-2] + "ying"}
        return forms | {base + "ing" if base.endswith(("ee", "oe", "ye")) else base[:-1] + "ing"}
    if re.search("[^aeiou]y$", base):
        return {base[:-1] + "ies", base[:-1] + "ied", base + "ing"}
    forms = {base + ("es" if base.endswith(("s", "x", "z", "ch", "sh")) else "s")}
    if base.endswith("o"):
        forms.add(base + "es")
    double = base + base[-1]
    if _SHORT.fullmatch(base):
        return forms | {double + "ed", double + "ing"}
    forms |= {base + "ed", base + "ing"}
    if re.search("[^aeiou][aeiou][^aeiouywx]$", base):  # travelled and traveled
        forms |= {double + "ed", double + "ing"}
    return forms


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
        found = self._call(
            "memory_get",
            {
                "memory_id": ref.memory_id,
                "version": ref.version,
                "fields": list(ref.fields),
                "purpose": PURPOSE,
            },
        )
        return None if found is None else Memory(ref, dict(found["fields"]))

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
            if error.code == "not_found":
                return None
            raise HearthError("core_unavailable") from None
