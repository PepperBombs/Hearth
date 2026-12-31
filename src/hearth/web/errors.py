"""What the browser may see when something fails: a status, a code, a fixed text."""

from __future__ import annotations

from typing import NoReturn

from ..errors import MESSAGES, HearthError

# Codes of docs/WEB_API.md. The texts carry no data and never vary.
STATUS = {
    "invalid_request": 400,
    "host_rejected": 400,
    "unauthenticated": 401,
    "login_code_rejected": 401,
    "origin_rejected": 403,
    "forbidden": 403,
    "not_found": 404,
    "method_not_allowed": 405,
    "version_conflict": 409,
    "conflict": 409,
    "already_decided": 409,
    "recipient_not_declared": 409,
    "request_outdated": 409,
    "conversation_busy": 409,
    "body_too_large": 413,
    "unsupported_media_type": 415,
    "limit_exceeded": 429,
    "internal_error": 500,
    "core_unavailable": 503,
    "ember_unavailable": 503,
    "model_unavailable": 503,
    "outcome_unknown": 504,
    "timeout": 504,  # only as an event of a stream that has already begun
}
TEXTS = {
    **{code: MESSAGES[code] for code in STATUS if code in MESSAGES},
    "unauthenticated": "Sign in with a sign-in code.",
    "host_rejected": "This address is not served. Use the same port when forwarding.",
    "login_code_rejected": "The sign-in code was not accepted.",
    "origin_rejected": "Only this site's own pages may do this.",
    "method_not_allowed": "The path does not support this method.",
    "conversation_busy": "This conversation already has a turn in progress.",
    "body_too_large": "The request is too large.",
    "unsupported_media_type": "The request must be JSON.",
    "core_unavailable": "The core is not available.",
    "ember_unavailable": "Ember is not available.",
    "model_unavailable": "No local model is available.",
    "timeout": "The answer took too long.",
}


class WebError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    @property
    def status(self) -> int:
        return STATUS[self.code]

    def as_dict(self) -> dict[str, object]:
        return {"error": {"code": self.code, "message": TEXTS[self.code]}}


def need(condition: object) -> None:
    if not condition:
        raise WebError("invalid_request")


def from_core(error: HearthError) -> NoReturn:
    """The core's refusals keep their code. It refusing *us* is our own fault."""
    code = error.code
    if code in ("unavailable", "unauthenticated"):
        code = "core_unavailable"
    raise WebError(code if code in STATUS else "internal_error") from None


def from_ember(code: str) -> str:
    """Ember is a less trusted peer, so only known codes pass."""
    if code == "unavailable":
        return "ember_unavailable"
    known = {
        "invalid_request", "not_found", "limit_exceeded", "conversation_busy",
        "core_unavailable", "model_unavailable", "timeout",
    }  # fmt: skip
    return code if code in known else "internal_error"
