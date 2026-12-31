"""Exact substring matching over an already authorised set of texts.

There is no index and no segmentation, so one- and two-character Chinese
queries work and there are no global term statistics to leak.
"""

from __future__ import annotations

import unicodedata

SNIPPET_CONTEXT = 40


def _fold(char: str) -> str:
    return unicodedata.normalize("NFKC", char).casefold()


def normalize(text: str) -> str:
    """Fold width, compatibility forms and case. Not simplified/traditional."""
    return "".join(_fold(char) for char in unicodedata.normalize("NFC", text))


def query_terms(query: str) -> list[str]:
    """Whitespace-separated terms; a record must contain all of them."""
    return list(dict.fromkeys(normalize(query).split()))


def match_score(terms: list[str], title: str | None, body: str | None) -> int | None:
    """None if any term is absent. Title hits rank above body-only hits."""
    folded_title = normalize(title) if title is not None else ""
    folded_body = normalize(body) if body is not None else ""
    if not all(term in folded_title or term in folded_body for term in terms):
        return None
    return sum(term in folded_title for term in terms)


def snippet(terms: list[str], body: str) -> str:
    """Original text around the first match, or the start of the body."""
    text = unicodedata.normalize("NFC", body)
    origin: list[int] = []
    parts: list[str] = []
    for index, char in enumerate(text):
        piece = _fold(char)
        parts.append(piece)
        origin.extend([index] * len(piece))
    folded = "".join(parts)
    hits = [(position, term) for term in terms if (position := folded.find(term)) >= 0]
    if hits:
        position, term = min(hits)
        start, end = origin[position], origin[position + len(term) - 1] + 1
    else:
        start = end = 0
    left, right = max(0, start - SNIPPET_CONTEXT), min(len(text), end + SNIPPET_CONTEXT)
    return ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")
