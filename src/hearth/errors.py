"""Public errors. Messages are fixed per code so they cannot carry stored data."""

from __future__ import annotations

MESSAGES = {
    "unauthenticated": "The credential was not accepted.",
    "invalid_request": "The request is not valid.",
    "not_found": "No accessible record matches this request.",
    "forbidden": "This operation is not permitted.",
    "version_conflict": "The expected version is not current. Nothing was changed.",
    "conflict": "The request conflicts with stored state. Nothing was changed.",
    "limit_exceeded": "A limit was reached. Nothing was changed.",
    "unavailable": "The service cannot complete the request safely.",
    "internal_error": "The request failed.",
}


class HearthError(Exception):
    """What a caller may see. The precise reason is only in the audit log."""

    def __init__(self, code: str, request_id: str | None = None) -> None:
        super().__init__(MESSAGES[code])
        self.code = code
        self.request_id = request_id

    def as_dict(self) -> dict[str, object]:
        return {
            "error": {"code": self.code, "message": MESSAGES[self.code]},
            "request_id": self.request_id,
        }


class Refusal(Exception):
    """Internal: abort the transaction, audit ``reason``, show only ``code``."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


class StorageError(Exception):
    """The database is missing, unsafe, or not at the expected schema version."""
