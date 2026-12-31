"""Public errors. Messages are fixed per code so they cannot carry stored data."""

from __future__ import annotations

MESSAGES = {
    "unauthenticated": "The credential was not accepted.",
    "invalid_request": "The request is not valid.",
    "not_found": "No accessible record matches this request.",
    "forbidden": "This operation is not permitted.",
    "version_conflict": "The expected version is not current. Nothing was changed.",
    "conflict": "The request conflicts with stored state. Nothing was changed.",
    "propose_instead": "Agents cannot change memories. Nothing was changed. Use memory_propose for"
    " a new memory or memory_propose_update for a change. The owner decides.",
    "too_many_proposals": "Too many of your proposals are waiting for the owner. Nothing was"
    " recorded.",
    "already_decided": "This proposal has already been decided. Nothing was changed.",
    "recipient_not_declared": "No recipient is declared behind this agent, so it cannot receive"
    " anything. Declare one with agent-provider, then approve again.",
    "request_outdated": "This request can no longer be approved: since the agent asked, the"
    " recipient behind it has changed or Hearth was upgraded. The agent has to ask again.",
    "approval_ended": "An upgrade of Hearth ended the approval, not the owner. It has to be"
    " given again.",
    "limit_exceeded": "A limit was reached. Nothing was changed.",
    "invalid_bundle": "The bundle was not accepted. Nothing was changed.",
    "outcome_unknown": "The connection was lost before the result arrived. The change may or may"
    " not have been made. Check the stored state before repeating it.",
    "unavailable": "The service cannot complete the request safely.",
    "internal_error": "The request failed.",
    # Only from Ember.
    "conversation_busy": "This conversation already has a message in progress.",
    "core_unavailable": "The core could not be consulted. Nothing was answered without it.",
    "model_unavailable": "The local model is not available.",
    "timeout": "The answer took too long.",
}


class HearthError(Exception):
    """What a caller may see. The precise reason is only in the audit log."""

    def __init__(
        self, code: str, request_id: str | None = None, *, message: str | None = None
    ) -> None:
        """``message`` may only add a fixed reason code to the text for ``code``."""
        self.message = MESSAGES[code] if message is None else message
        super().__init__(self.message)
        self.code = code
        self.request_id = request_id

    def as_dict(self) -> dict[str, object]:
        return {
            "error": {"code": self.code, "message": self.message},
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
