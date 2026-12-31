"""Append-only audit rows: ids, registered names and reason codes only."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass
class AuditContext:
    """Facts about the current request. Only validated values may be set here."""

    request_id: str
    action: str
    occurred_at: str
    actor_kind: str = "unknown"
    actor_id: str | None = None
    memory_id: str | None = None
    version: int | None = None
    purpose: str | None = None
    recipient: str | None = None
    peer_uid: int | None = None
    claimed_actor_id: str | None = None
    proposal_id: str | None = None

    @property
    def principal_id(self) -> str:
        """The authenticated caller. Only valid after authentication."""
        if self.actor_id is None:
            raise RuntimeError("caller is not authenticated")
        return self.actor_id

    def record(
        self,
        conn: sqlite3.Connection,
        result: str,
        reason: str,
        *,
        memory_id: str | None = None,
        version: int | None = None,
        grant_id: str | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO audit_events (occurred_at, request_id, actor_kind, actor_id, action,"
            " memory_id, version, grant_id, purpose, recipient, result, reason,"
            " peer_uid, claimed_actor_id, proposal_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                self.occurred_at,
                self.request_id,
                self.actor_kind,
                self.actor_id,
                self.action,
                memory_id if memory_id is not None else self.memory_id,
                version if version is not None else self.version,
                grant_id,
                self.purpose,
                self.recipient,
                result,
                reason,
                self.peer_uid,
                self.claimed_actor_id,
                self.proposal_id,
            ),
        )
