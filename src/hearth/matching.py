"""Which words of a query a text contains. Shared by the core's search and by Ember."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from functools import lru_cache

MAX_QUERY = 100  # of one query given to ``lacking``

_HAN_SIGN = re.compile(r"[\u3400-\u9fff]")
# What is compared: a run of Chinese, or a whole word of another script with its inner signs.
_PART = re.compile(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+(?:[-.'’][^\W_\u3400-\u9fff]+)*")
_VOWELS = re.compile("[aeiouy]+")
_SHORT = re.compile("[^aeiouy]*[aeiouy][^aeiouywx]")  # plan, stop: doubles its last letter


def lacking(queries: Collection[str], text: str) -> list[str]:
    """The searched words that a text does not contain.

    The search also returns memories that match only in part, and this tells which part
    is missing. The queries say the same in several languages, so only the one that fits
    the text best counts. A Chinese word is not delimited, so it is covered piece by piece.
    Any other word must be there as a whole, at most with another ordinary English ending:
    names that begin alike are different names.
    """
    known = set(_parts(text))
    found = [_shortfall(query[:MAX_QUERY], text, known) for query in queries]
    best = min((one for one in found if one is not None), key=lambda one: one[0], default=None)
    return list(dict.fromkeys(best[1])) if best else []


def coverage(query: str, text: str) -> tuple[float, list[str]]:
    """How much of a query a text contains, by length, and the words it lacks."""
    query, text = (unicodedata.normalize("NFKC", one) for one in (query, text))
    found = _shortfall(query, text, set(_parts(text)))
    return (0.0, []) if found is None else (1 - found[0], list(dict.fromkeys(found[1])))


def pieces(query: str) -> list[str]:
    """What to look for when only a part of the query matches, for showing the place."""
    found = []
    for part in _parts(unicodedata.normalize("NFKC", query)):
        if _HAN_SIGN.match(part):
            found += [part[start : start + 2] for start in range(max(1, len(part) - 1))]
        else:
            found.append(part.casefold())
    return found


def _shortfall(query: str, text: str, known: Collection[str]) -> tuple[float, list[str]] | None:
    parts = _parts(query)
    missing = [piece for part in parts for piece in _uncovered(part, text, known)]
    size = sum(map(len, parts))
    return (sum(map(len, missing)) / size, missing) if size else None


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


@lru_cache(maxsize=4096)
def _bases(word: str) -> frozenset[str]:
    """The word, and every word that it is a regular plural, -ed or -ing form of."""
    if not (word.isascii() and word.isalpha()):
        return frozenset({word})
    shorter = (word[:-cut] + end for cut in range(1, 5) for end in ("", "e", "y", "ie"))
    return frozenset({word, *(base for base in shorter if word in _inflected(base))})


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
