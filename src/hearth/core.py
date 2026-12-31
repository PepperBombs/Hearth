"""Shared request handling: authentication, one transaction, one audit trail."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import NoReturn, TypedDict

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
    """Base for the two entry points. The credential is the only identity input.

    With ``separated``, an agent's credential also counts only from the uid the
    owner registered for that agent. ``peer_uid`` comes from the kernel. One
    instance serves one session, which ends when that registration changes.
    """

    principal_kind: str
    _refused_action: str  # audit name of a call that matched no use case

    def __init__(
        self,
        database: Database,
        token: str,
        *,
        clock: Clock = utc_now,
        peer_uid: int | None = None,
        separated: bool = False,
    ) -> None:
        self._db = database
        self._token_hash = hash_token(token)
        self._clock = clock
        self._peer_uid = peer_uid
        self._separated = separated
        self._binding_id: str | None = None

    def _authenticate(self, conn: sqlite3.Connection, ctx: AuditContext) -> None:
        row = conn.execute(
            "SELECT principal_kind, principal_id, revoked_at FROM credentials WHERE token_hash = ?",
            (self._token_hash,),
        ).fetchone()
        if row is None:
            raise Refusal("unauthenticated", "credential_unknown")
        unproven = self._unproven(conn, row) if self._separated else None
        if unproven is None:
            ctx.actor_kind, ctx.actor_id = row["principal_kind"], row["principal_id"]
        else:
            ctx.claimed_actor_id = row["principal_id"]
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
        if unproven is not None:
            raise Refusal("unauthenticated", unproven)

    def _unproven(self, conn: sqlite3.Connection, credential: sqlite3.Row) -> str | None:
        """Why this peer is not shown to be the principal of the credential."""
        if credential["principal_kind"] == "owner":
            # The owner's socket has already checked the uid; an agent's has not.
            return None if self.principal_kind == "owner" else "owner_uid_not_proven"
        binding = conn.execute(
            "SELECT uid, binding_id FROM agent_uids WHERE agent_id = ?",
            (credential["principal_id"],),
        ).fetchone()
        if binding is None:
            return "agent_uid_not_registered"
        if self._peer_uid is None or binding["uid"] != self._peer_uid:
            return "agent_uid_mismatch"
        if self._binding_id is None:
            self._binding_id = binding["binding_id"]
        return None if self._binding_id == binding["binding_id"] else "agent_uid_registered_anew"

    @contextmanager
    def _operation(self, action: str) -> Iterator[tuple[sqlite3.Connection, AuditContext]]:
        """Run one use case. Domain changes and their audit commit together.

        A refusal rolls everything back and then audits the denial. If the
        policy or audit tables cannot be used, the caller gets ``unavailable``.
        """
        ctx = AuditContext(
            model.new_id("req"), action, format_time(self._clock()), peer_uid=self._peer_uid
        )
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

    # -- transport hooks ---------------------------------------------------------

    def reject(self, code: str, reason: str) -> NoReturn:
        """Audit a call that the transport refused before it reached a use case."""
        with self._operation(self._refused_action):
            raise Refusal(code, reason)
        raise AssertionError("a refusal always raises")

    def check(self) -> str:
        """Fail unless the credential, policy store and audit log are usable."""
        with self._operation("session.start") as (conn, ctx):
            ctx.record(conn, "allowed", "authenticated")
            return ctx.principal_id

    @classmethod
    def _purpose_of(
        cls, conn: sqlite3.Connection, ctx: AuditContext, purpose: str | None
    ) -> str | None:
        """The registered purpose of a call. The owner sets the one used when none is named."""
        if purpose is None:
            purpose = conn.execute(
                "SELECT purpose FROM agents WHERE agent_id = ?", (ctx.principal_id,)
            ).fetchone()[0]
        if purpose is None or not cls._registered_purpose(conn, ctx, purpose):
            return None
        return purpose

    @staticmethod
    def _registered_purpose(conn: sqlite3.Connection, ctx: AuditContext, purpose: str) -> bool:
        """Only owner-registered purposes reach the audit log."""
        purpose = model.purpose(purpose)
        known = conn.execute("SELECT 1 FROM purposes WHERE purpose = ?", (purpose,)).fetchone()
        if known:
            ctx.purpose = purpose
        return known is not None


def record_refusal(
    database: Database, reason: str, *, clock: Clock = utc_now, peer_uid: int | None = None
) -> None:
    """Audit a connection that was refused before it presented a credential."""
    ctx = AuditContext(
        model.new_id("req"), "session.start", format_time(clock()), peer_uid=peer_uid
    )
    with database.transaction() as conn:
        ctx.record(conn, "denied", reason)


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


def insert_memory(conn: sqlite3.Connection, scope: str, now: str) -> str:
    """Every memory is the owner's to manage. ``writer_agent_id`` is only history."""
    memory_id = model.new_id("mem")
    conn.execute("INSERT INTO memories VALUES (?, ?, 1, NULL, ?)", (memory_id, scope, now))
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
