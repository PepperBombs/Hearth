"""Domain vocabulary and input validation shared by every entry point."""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from typing import Any, TypeGuard

from .errors import Refusal

KINDS = (
    "event",
    "fact",
    "preference",
    "decision",
    "relation",
    "project_context",
    "goal",
    "working",
)
AGENT_ASSERTIONS = ("agent_claim", "inference")
ACTIONS = ("read", "disclose")
# The only fields a grant can name. The id and version always accompany them.
FIELDS = ("title", "body", "kind", "assertion_status", "evidence", "occurred_at", "author")

MAX_TITLE = 200
MAX_BODY = 65_536
MAX_EVIDENCE = 2_000
MAX_QUERY = 200
MAX_PAGE = 20
MAX_UID = 2**32 - 2  # the last one means "no user" to the kernel
MAX_PENDING_REQUESTS = 50
MAX_GRANT_SECONDS = 366 * 24 * 3600

_SCOPE = re.compile(r"[a-z0-9][a-z0-9:_/-]{0,99}")
_PURPOSE = re.compile(r"[a-z0-9][a-z0-9 _-]{0,63}")
_PROVIDER = re.compile(r"provider:[a-z0-9][a-z0-9._-]{0,63}")
_ID = re.compile(r"(mem|agt|own|grt|acc|req|crd)_[0-9a-f]{32}")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(16)}"


def is_id(value: Any, prefix: str) -> bool:
    return isinstance(value, str) and value.startswith(prefix + "_") and bool(_ID.fullmatch(value))


def is_provider(value: Any) -> bool:
    return isinstance(value, str) and bool(_PROVIDER.fullmatch(value))


def is_recipient(value: Any) -> TypeGuard[str]:
    return is_provider(value) or (
        isinstance(value, str) and value.startswith("agent:") and is_id(value[6:], "agt")
    )


def invalid(reason: str = "invalid_argument") -> Refusal:
    return Refusal("invalid_request", reason)


def require(condition: bool) -> None:
    if not condition:
        raise invalid()


def text(value: object, limit: int) -> str:
    if not (isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())):
        raise invalid()
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise invalid() from None
    return value


def optional_text(value: object, limit: int) -> str | None:
    return None if value is None else text(value, limit)


def scope(value: object) -> str:
    if not (isinstance(value, str) and bool(_SCOPE.fullmatch(value))):
        raise invalid()
    return value


def purpose(value: object) -> str:
    if not (isinstance(value, str) and bool(_PURPOSE.fullmatch(value))):
        raise invalid()
    return value


def positive(value: object) -> int:
    if not (isinstance(value, int) and not isinstance(value, bool) and 1 <= value < 2**31):
        raise invalid()
    return value


def choice(value: object, options: tuple[str, ...]) -> str:
    if not (isinstance(value, str) and value in options):
        raise invalid()
    return value


def fields(value: object) -> tuple[str, ...]:
    """Canonical order, no duplicates, never empty."""
    if not (isinstance(value, (list, tuple)) and len(value) > 0):
        raise invalid()
    require(all(isinstance(item, str) and item in FIELDS for item in value))
    return tuple(name for name in FIELDS if name in value)


def timestamp(value: object) -> str:
    if not (isinstance(value, str) and len(value) <= 40):
        raise invalid()
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise invalid() from None
    require(parsed.tzinfo is not None)
    return value


def optional_timestamp(value: object) -> str | None:
    return None if value is None else timestamp(value)
