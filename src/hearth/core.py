"""Shared request handling: authentication, one transaction, one audit trail."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TypedDict

from . import model
from .audit import AuditContext
from .errors import HearthError, Refusal, StorageError
from .storage import Database, format_time

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def hash_token(token: str) -> str:
    """Plain sha256 is adequate because tokens are 256 random bits, not passwords."""
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def issue_credential(conn: sqlite3.Connection, kind: str, principal_id: str, now: str) -> str:
    token = f"hearth_{kind}_{secrets.token_urlsafe(32)}"
    conn.execute(
        "INSERT INTO credentials VALUES (?, ?, ?, ?, ?, NULL)",
        (model.new_id("crd"), hash_token(token), kind, principal_id, now),
    )
    return token


class Service:
    """Base for the two entry points. The credential is the only identity input."""

    principal_kind: str

    def __init__(self, database: Database, token: str, *, clock: Clock = utc_now) -> None:
        self._db = database
        self._token_hash = hash_token(token)
        self._clock = clock

    def _authenticate(self, conn: sqlite3.Connection, ctx: AuditContext) -> None:
        row = conn.execute(
            "SELECT principal_kind, principal_id, revoked_at FROM credentials WHERE token_hash = ?",
            (self._token_hash,),
        ).fetchone()
        if row is None:
            raise Refusal("unauthenticated", "credential_unknown")
        ctx.actor_kind, ctx.actor_id = row["principal_kind"], row["principal_id"]
        if row["revoked_at"] is not None:
            raise Refusal("unauthenticated", "credential_revoked")
        if row["principal_kind"] != self.principal_kind:
            raise Refusal("unauthenticated", f"{row['principal_kind']}_credential_on_wrong_channel")
        if self.principal_kind == "agent":
            agent = conn.execute(
                "SELECT status FROM agents WHERE agent_id = ?", (row["principal_id"],)
            ).fetchone()
            if agent is None or agent["status"] != "active":
                raise Refusal("unauthenticated", "agent_disabled")

    @contextmanager
    def _operation(self, action: str) -> Iterator[tuple[sqlite3.Connection, AuditContext]]:
        """Run one use case. Domain changes and their audit commit together.

        A refusal rolls everything back and then audits the denial. If the
        policy or audit tables cannot be used, the caller gets ``unavailable``.
        """
        ctx = AuditContext(model.new_id("req"), action, format_time(self._clock()))
        try:
            try:
                with self._db.transaction() as conn:
                    # Taken under the lock, so waiting cannot outlive an expiry.
                    ctx.occurred_at = format_time(self._clock())
                    self._authenticate(conn, ctx)
                    yield conn, ctx
            except Refusal as refusal:
                with self._db.transaction() as conn:
                    ctx.record(conn, "denied", refusal.reason)
                raise HearthError(refusal.code, ctx.request_id) from None
        except (sqlite3.Error, StorageError):
            raise HearthError("unavailable", ctx.request_id) from None

    @staticmethod
    def _registered_purpose(conn: sqlite3.Connection, ctx: AuditContext, purpose: str) -> bool:
        """Only owner-registered purposes reach the audit log."""
        purpose = model.purpose(purpose)
        known = conn.execute("SELECT 1 FROM purposes WHERE purpose = ?", (purpose,)).fetchone()
        if known:
            ctx.purpose = purpose
        return known is not None


class Content(TypedDict):
    """Validated parts of a memory version that its author chooses."""

    kind: str
    title: str
    body: str
    evidence: str | None
    occurred_at: str | None


def insert_version(
    conn: sqlite3.Connection,
    *,
    memory_id: str,
    version: int,
    kind: str,
    title: str,
    body: str,
    evidence: str | None,
    occurred_at: str | None,
    author: tuple[str, str],
    status: str,
    now: str,
) -> None:
    """Append a version and mark which earlier ones it supersedes.

    Only the owner can displace something the owner confirmed. A newer agent
    claim sits beside a confirmed version instead of superseding it.
    """
    conn.execute(
        "INSERT INTO memory_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
        (memory_id, version, kind, title, body, evidence, occurred_at, *author, status, now),
    )
    keep_confirmed = (
        "" if status == "user_confirmed" else " AND asserted_status != 'user_confirmed'"
    )
    conn.execute(
        "UPDATE memory_versions SET superseded_by = ? WHERE memory_id = ? AND version < ?"
        f" AND superseded_by IS NULL{keep_confirmed}",
        (version, memory_id, version),
    )
    conn.execute(
        "UPDATE memories SET current_version = ? WHERE memory_id = ?", (version, memory_id)
    )


def insert_memory(
    conn: sqlite3.Connection, scope: str, writer_agent_id: str | None, now: str
) -> str:
    memory_id = model.new_id("mem")
    conn.execute(
        "INSERT INTO memories VALUES (?, ?, 1, ?, ?)", (memory_id, scope, writer_agent_id, now)
    )
    return memory_id


def validated_content(
    *, kind: str, title: str, body: str, evidence: str | None, occurred_at: str | None
) -> Content:
    return {
        "kind": model.choice(kind, model.KINDS),
        "title": model.text(title, model.MAX_TITLE),
        "body": model.text(body, model.MAX_BODY),
        "evidence": model.optional_text(evidence, model.MAX_EVIDENCE),
        "occurred_at": model.optional_timestamp(occurred_at),
    }
