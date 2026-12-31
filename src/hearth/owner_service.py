"""The owner's separate path: approvals, revocation, confirmation and deletion.

Nothing in the MCP server imports this module.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath
from typing import Any

from . import model, policy, proposals, search, transfer
from .audit import AuditContext
from .contracts import MarkdownRecord, PortableSnapshot, ScanIssue
from .core import (
    Clock,
    Content,
    Service,
    insert_memory,
    insert_version,
    issue_credential,
    utc_now,
    validated_content,
)
from .errors import HearthError, Refusal
from .storage import Database, format_time

SEPARATED_NOTE = (
    "An agent's credential is accepted only from the uid registered for that agent."
    " File permissions and separate system users are still up to the deployment."
)
SINGLE_USER_NOTE = (
    "No isolation: every process of this user can read the database and all credentials,"
    " and any agent can use another's credential. Registered uids are not checked."
)


def _uid_map() -> list[str]:
    try:
        lines = Path("/proc/self/uid_map").read_text().splitlines()
    except OSError:
        return []
    return [" ".join(line.split()) for line in lines]


def initialize(database: Database, *, clock: Clock = utc_now) -> str:
    """Create the database and its single owner. Returns the owner credential once."""
    database.create()
    now = format_time(clock())
    with database.transaction() as conn:
        owner_id = model.new_id("own")
        conn.execute("INSERT INTO owners VALUES (?, 1, ?)", (owner_id, now))
        token = issue_credential(conn, "owner", owner_id, now)
        AuditContext(model.new_id("req"), "owner.initialize", now, "owner", owner_id).record(
            conn, "allowed", "initialized"
        )
    return token


@dataclass(frozen=True)
class GrantProposal:
    agent_id: str
    memory_id: str
    version: int
    fields: tuple[str, ...]
    purpose: str
    action: str
    recipient: str
    not_before: str
    expires_at: str
    access_request_id: str | None = None


@dataclass(frozen=True)
class ApprovalPreview:
    """What the owner must see before approving. ``digest`` binds the approval to it."""

    proposal: GrantProposal
    agent_name: str
    scope: str
    current_version: int
    content: dict[str, object]
    # Everyone who receives the data, and whether a separate approval exists.
    recipient_chain: list[dict[str, object]]
    # What the agent still lacks after this approval: "read", "disclose", both or nothing.
    still_needed: list[str]
    digest: str


class OwnerService(Service):
    principal_kind = "owner"
    _refused_action = "owner.call"

    # -- agents, purposes and recipients ---------------------------------------

    def register_agent(
        self,
        *,
        name: str,
        model_provider: str = "unknown",
        purpose: str | None = None,
        propose_scopes: Iterable[str] = (),
        may_request_access: bool = False,
        uid: int | None = None,
    ) -> dict[str, str]:
        """Create an agent identity. The token is returned once and never stored.

        It has access to nothing. Without a declared provider it never gets any content.
        """
        with self._operation("agent.register") as (conn, ctx):
            model.text(name, 100)
            self._check_provider(conn, model_provider)
            if conn.execute("SELECT 1 FROM agents WHERE name = ?", (name,)).fetchone():
                raise Refusal("conflict", "agent_name_taken")
            model.require(isinstance(may_request_access, bool))
            agent_id = model.new_id("agt")
            if purpose is not None:
                self._need_purpose(conn, ctx, purpose)
            conn.execute(
                "INSERT INTO agents (agent_id, name, status, model_provider, created_at, purpose,"
                " may_request_access) VALUES (?, ?, 'active', ?, ?, ?, ?)",
                (agent_id, name, model_provider, ctx.occurred_at, purpose, may_request_access),
            )
            conn.executemany(
                "INSERT INTO agent_propose_scopes VALUES (?, ?, ?)",
                [
                    (agent_id, model.scope(item), ctx.occurred_at)
                    for item in sorted(set(propose_scopes))
                ],
            )
            if uid is not None:
                self._bind(conn, ctx, agent_id, uid)
            token = issue_credential(conn, "agent", agent_id, ctx.occurred_at)
            ctx.recipient = f"agent:{agent_id}"
            ctx.record(conn, "allowed", "agent_registered")
            return {"agent_id": agent_id, "token": token}

    def rotate_agent_credential(self, agent_id: str) -> str:
        with self._operation("agent.rotate_credential") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            self._revoke_credentials(conn, ctx, agent_id)
            token = issue_credential(conn, "agent", agent_id, ctx.occurred_at)
            ctx.record(conn, "allowed", "credential_rotated")
            return token

    def disable_agent(self, agent_id: str) -> None:
        with self._operation("agent.disable") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            conn.execute("UPDATE agents SET status = 'disabled' WHERE agent_id = ?", (agent_id,))
            conn.execute("DELETE FROM agent_uids WHERE agent_id = ?", (agent_id,))
            self._revoke_credentials(conn, ctx, agent_id)
            self._bump_epoch(conn, agent_id)
            ctx.record(conn, "allowed", "agent_disabled")

    def bind_agent(self, agent_id: str, uid: int) -> None:
        """Register the only uid this agent may connect from, replacing any other.

        Sessions the agent has open end, even if the uid stays the same.
        """
        with self._operation("agent.bind_uid") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            self._bind(conn, ctx, agent_id, uid)
            self._bump_epoch(conn, agent_id)
            ctx.record(conn, "allowed", "agent_uid_registered")

    def unbind_agent(self, agent_id: str) -> None:
        """Without a uid, the agent is refused by a core in separated mode."""
        with self._operation("agent.unbind_uid") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            removed = conn.execute("DELETE FROM agent_uids WHERE agent_id = ?", (agent_id,))
            if removed.rowcount == 0:
                raise Refusal("not_found", "agent_uid_not_registered")
            self._bump_epoch(conn, agent_id)
            ctx.record(conn, "allowed", "agent_uid_removed")

    @staticmethod
    def _bind(conn: sqlite3.Connection, ctx: AuditContext, agent_id: str, uid: int) -> None:
        model.require(type(uid) is int and 0 <= uid <= model.MAX_UID)
        if conn.execute(
            "SELECT 1 FROM agent_uids WHERE uid = ? AND agent_id != ?", (uid, agent_id)
        ).fetchone():
            raise Refusal("conflict", "uid_registered_for_another_agent")
        conn.execute(
            # Only this agent's own row may give way; a taken uid still fails.
            "INSERT INTO agent_uids VALUES (?, ?, ?, ?) ON CONFLICT (agent_id) DO UPDATE SET"
            " uid = excluded.uid, binding_id = excluded.binding_id,"
            " registered_at = excluded.registered_at",
            (agent_id, uid, model.new_id("bnd"), ctx.occurred_at),
        )

    def status(self) -> dict[str, object]:
        """How this core tells agents apart, and what that is worth."""
        with self._operation("core.status") as (conn, ctx):
            ctx.record(conn, "allowed", "owner_access")
        return {
            "mode": "separated" if self._separated else "single-user",
            "agent_uid_required": self._separated,
            "agents_isolated_from_each_other": self._separated,
            "note": SEPARATED_NOTE if self._separated else SINGLE_USER_NOTE,
            "uid_namespace": {"of": "the core process", "uid_map": _uid_map()},
        }

    def set_model_provider(self, agent_id: str, model_provider: str) -> None:
        """Declare who sits behind an agent. After a change no earlier grant counts any more,
        not even if it is changed back, so both have to be approved again."""
        with self._operation("agent.set_provider") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            self._check_provider(conn, model_provider)
            conn.execute(
                "UPDATE agents SET declaration = declaration + (model_provider != ?1),"
                " model_provider = ?1 WHERE agent_id = ?2",
                (model_provider, agent_id),
            )
            self._bump_epoch(conn, agent_id)
            ctx.record(conn, "allowed", "provider_changed")

    def set_agent_purpose(self, agent_id: str, purpose: str) -> None:
        """The purpose used when a call of this agent names none."""
        with self._operation("agent.set_purpose") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            self._need_purpose(conn, ctx, purpose)
            conn.execute("UPDATE agents SET purpose = ? WHERE agent_id = ?", (purpose, agent_id))
            ctx.record(conn, "allowed", "purpose_changed")

    def set_proposing(self, agent_id: str, scope: str, allowed: bool) -> None:
        """Let an agent propose in one scope, or stop it. What already waits stays waiting."""
        with self._operation("agent.set_proposing") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            model.require(isinstance(allowed, bool))
            if allowed:
                conn.execute(
                    "INSERT OR IGNORE INTO agent_propose_scopes VALUES (?, ?, ?)",
                    (agent_id, model.scope(scope), ctx.occurred_at),
                )
            else:
                conn.execute(
                    "DELETE FROM agent_propose_scopes WHERE agent_id = ? AND scope = ?",
                    (agent_id, model.scope(scope)),
                )
            ctx.record(conn, "allowed", "proposing_allowed" if allowed else "proposing_withdrawn")

    def set_requesting(self, agent_id: str, allowed: bool) -> None:
        """Let an agent ask for access, or stop it. What already waits stays waiting."""
        with self._operation("agent.set_requesting") as (conn, ctx):
            self._agent(conn, ctx, agent_id)
            model.require(isinstance(allowed, bool))
            conn.execute(
                "UPDATE agents SET may_request_access = ? WHERE agent_id = ?", (allowed, agent_id)
            )
            ctx.record(conn, "allowed", "requesting_allowed" if allowed else "requesting_withdrawn")

    def list_agents(self) -> list[dict[str, object]]:
        with self._operation("agent.list") as (conn, ctx):
            ctx.record(conn, "allowed", "owner_access")
            rows = conn.execute(
                "SELECT agent_id, name, status, model_provider, purpose, may_request_access, uid"
                " FROM agents LEFT JOIN agent_uids USING (agent_id) ORDER BY agent_id"
            ).fetchall()

            def scopes(table: str) -> dict[str, list[str]]:
                found: dict[str, list[str]] = {}
                for row in conn.execute(f"SELECT agent_id, scope FROM {table} ORDER BY scope"):
                    found.setdefault(row["agent_id"], []).append(row["scope"])
                return found

            proposing, former = scopes("agent_propose_scopes"), scopes("agent_write_scopes")
            return [
                {
                    **dict(row),
                    "may_request_access": bool(row["may_request_access"]),
                    "recipient_declared": model.is_provider(row["model_provider"]),
                    "propose_scopes": proposing.get(row["agent_id"], []),
                    "former_write_scopes": former.get(row["agent_id"], []),
                }
                for row in rows
            ]

    def add_purpose(self, purpose: str) -> None:
        with self._operation("purpose.add") as (conn, ctx):
            conn.execute(
                "INSERT OR IGNORE INTO purposes VALUES (?, ?)",
                (model.purpose(purpose), ctx.occurred_at),
            )
            ctx.purpose = purpose
            ctx.record(conn, "allowed", "purpose_registered")

    def add_provider(self, recipient: str) -> None:
        """Make a provider nameable in a grant. This approves nothing by itself."""
        with self._operation("provider.add") as (conn, ctx):
            model.require(model.is_provider(recipient))
            conn.execute(
                "INSERT OR IGNORE INTO providers VALUES (?, ?)", (recipient, ctx.occurred_at)
            )
            ctx.recipient = recipient
            ctx.record(conn, "allowed", "provider_registered")

    @classmethod
    def _need_purpose(cls, conn: sqlite3.Connection, ctx: AuditContext, purpose: str) -> None:
        if not cls._registered_purpose(conn, ctx, purpose):
            raise Refusal("not_found", "purpose_unregistered")

    @staticmethod
    def _check_provider(conn: sqlite3.Connection, provider: str) -> None:
        if provider in ("none", "unknown"):
            return
        model.require(model.is_provider(provider))
        if not conn.execute("SELECT 1 FROM providers WHERE recipient = ?", (provider,)).fetchone():
            raise Refusal("not_found", "provider_unregistered")

    @staticmethod
    def _agent(conn: sqlite3.Connection, ctx: AuditContext, agent_id: str) -> sqlite3.Row:
        model.require(model.is_id(agent_id, "agt"))
        ctx.recipient = f"agent:{agent_id}"
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM agents WHERE agent_id = ? AND status = 'active'", (agent_id,)
        ).fetchone()
        if row is None:
            raise Refusal("not_found", "agent_unknown")
        return row

    @staticmethod
    def _revoke_credentials(conn: sqlite3.Connection, ctx: AuditContext, agent_id: str) -> None:
        conn.execute(
            "UPDATE credentials SET revoked_at = ? WHERE principal_kind = 'agent'"
            " AND principal_id = ? AND revoked_at IS NULL",
            (ctx.occurred_at, agent_id),
        )

    @staticmethod
    def _bump_epoch(conn: sqlite3.Connection, agent_id: str) -> None:
        conn.execute(
            "UPDATE agents SET grant_epoch = grant_epoch + 1 WHERE agent_id = ?", (agent_id,)
        )

    # -- memory --------------------------------------------------------------------

    def add_memory(
        self,
        *,
        scope: str,
        kind: str,
        title: str,
        body: str,
        evidence: str | None = None,
        occurred_at: str | None = None,
    ) -> dict[str, object]:
        """The owner's own statement, so it is stored as confirmed."""
        with self._operation("memory.add") as (conn, ctx):
            content = validated_content(
                kind=kind, title=title, body=body, evidence=evidence, occurred_at=occurred_at
            )
            memory_id = insert_memory(conn, model.scope(scope), ctx.occurred_at)
            return self._append(conn, ctx, memory_id, 1, content)

    def update_memory(
        self,
        *,
        memory_id: str,
        expected_version: int,
        kind: str,
        title: str,
        body: str,
        evidence: str | None = None,
        occurred_at: str | None = None,
    ) -> dict[str, object]:
        with self._operation("memory.update") as (conn, ctx):
            current = self._memory(conn, ctx, memory_id)["current_version"]
            content = validated_content(
                kind=kind, title=title, body=body, evidence=evidence, occurred_at=occurred_at
            )
            if model.positive(expected_version) != current:
                raise Refusal("version_conflict", "stale_expected_version")
            return self._append(conn, ctx, memory_id, current + 1, content)

    @staticmethod
    def _append(
        conn: sqlite3.Connection, ctx: AuditContext, memory_id: str, version: int, content: Content
    ) -> dict[str, object]:
        insert_version(
            conn,
            memory_id=memory_id,
            version=version,
            author=("owner", ctx.principal_id),
            status="user_confirmed",
            now=ctx.occurred_at,
            **content,
        )
        ctx.record(conn, "allowed", "user_confirmed", memory_id=memory_id, version=version)
        return {"memory_id": memory_id, "version": version, "assertion_status": "user_confirmed"}

    def get_memory(self, memory_id: str, version: int | None = None) -> dict[str, object]:
        with self._operation("memory.read") as (conn, ctx):
            memory = self._memory(conn, ctx, memory_id)
            ctx.version = memory["current_version"] if version is None else model.positive(version)
            row = self._version(conn, memory_id, ctx.version)
            ctx.record(conn, "released", "owner_access")
            origin = proposals.origin(conn, memory_id, ctx.version)
            return {**_owner_view(memory, row), "origin": origin}

    def history(self, memory_id: str) -> list[dict[str, object]]:
        with self._operation("memory.history") as (conn, ctx):
            memory = self._memory(conn, ctx, memory_id)
            rows = conn.execute(
                "SELECT * FROM memory_versions WHERE memory_id = ? ORDER BY version", (memory_id,)
            ).fetchall()
            ctx.record(conn, "released", "owner_access")
            return [
                {
                    **_owner_view(memory, row),
                    "origin": proposals.origin(conn, memory_id, row["version"]),
                }
                for row in rows
            ]

    def search_memories(self, query: str | None = None) -> list[dict[str, object]]:
        """Current versions, newest first; all of them when there is no query."""
        with self._operation("memory.search") as (conn, ctx):
            terms = []
            if query is not None:
                terms = search.query_terms(model.text(query, model.MAX_QUERY))
            rows = conn.execute(
                "SELECT v.*, m.scope, m.current_version FROM memories m JOIN memory_versions v"
                " ON v.memory_id = m.memory_id AND v.version = m.current_version"
                " ORDER BY v.created_at DESC, v.memory_id"
            ).fetchall()
            ctx.record(conn, "released", "owner_access")
            return [
                _owner_view(row, row)
                for row in rows
                if search.match_score(terms, row["title"], row["body"]) is not None
            ]

    def set_assertion(self, memory_id: str, version: int, status: str) -> None:
        """Confirm or dispute one version. This shares nothing with anyone."""
        with self._operation("memory.assert") as (conn, ctx):
            self._memory(conn, ctx, memory_id)
            ctx.version = model.positive(version)
            model.choice(status, ("user_confirmed", "disputed"))
            self._version(conn, memory_id, version)
            conn.execute(
                "UPDATE memory_versions SET asserted_status = ?"
                " WHERE memory_id = ? AND version = ?",
                (status, memory_id, version),
            )
            if status == "user_confirmed":
                # A newer agent claim no longer displaces this version; a newer
                # confirmed version still does.
                conn.execute(
                    "UPDATE memory_versions SET superseded_by = (SELECT MIN(version)"
                    " FROM memory_versions WHERE memory_id = ?1 AND version > ?2"
                    " AND asserted_status = 'user_confirmed')"
                    " WHERE memory_id = ?1 AND version = ?2",
                    (memory_id, version),
                )
                conn.execute(
                    "UPDATE memory_versions SET superseded_by = ?"
                    " WHERE memory_id = ? AND version < ? AND superseded_by IS NULL",
                    (version, memory_id, version),
                )
            ctx.record(conn, "allowed", status)

    def delete_memory(self, memory_id: str) -> None:
        """Remove content and history now; keep only a content-free tombstone."""
        with self._operation("memory.delete") as (conn, ctx):
            self._memory(conn, ctx, memory_id)
            transfer.bury(conn, memory_id, ctx.occurred_at)
            affected = conn.execute(
                "SELECT DISTINCT agent_id FROM grants WHERE memory_id = ? AND state = 'active'",
                (memory_id,),
            ).fetchall()
            conn.execute(
                "UPDATE grants SET state = 'revoked', revoked_at = ?"
                " WHERE memory_id = ? AND state = 'active'",
                (ctx.occurred_at, memory_id),
            )
            for row in affected:
                self._bump_epoch(conn, row["agent_id"])
            ctx.record(conn, "allowed", "deleted_by_owner")

    @staticmethod
    def _memory(conn: sqlite3.Connection, ctx: AuditContext, memory_id: str) -> sqlite3.Row:
        model.require(model.is_id(memory_id, "mem"))
        ctx.memory_id = memory_id
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
        ).fetchone()
        if row is None:
            raise Refusal("not_found", "object_missing")
        return row

    @staticmethod
    def _version(conn: sqlite3.Connection, memory_id: str, version: int) -> sqlite3.Row:
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM memory_versions WHERE memory_id = ? AND version = ?",
            (memory_id, version),
        ).fetchone()
        if row is None:
            raise Refusal("not_found", "version_missing")
        return row

    # -- proposals of agents ---------------------------------------------------------

    def list_proposals(self) -> list[dict[str, object]]:
        with self._operation("proposal.list") as (conn, ctx):
            ctx.record(conn, "allowed", "owner_access")
            return proposals.listed(conn)

    def get_proposal(self, proposal_id: str) -> dict[str, object]:
        """One proposal with its conflicts. The digest binds a decision to what is shown."""
        with self._operation("proposal.review") as (conn, ctx):
            row = proposals.find(conn, ctx, proposal_id)
            ctx.record(conn, "released", "owner_access")
            return proposals.review(conn, row, ctx.occurred_at)

    def accept_proposal(
        self,
        *,
        proposal_id: str,
        digest: str,
        revoke_older_grants: bool,
        correction: Mapping[str, Any] | None = None,
        replaces_memory_id: str | None = None,
    ) -> dict[str, object]:
        """Make it a memory, as proposed or in the owner's words. Shares it with nobody."""
        with self._operation("proposal.approve") as (conn, ctx):
            memory_id, version, revoked = proposals.approve(
                conn,
                ctx,
                proposal_id,
                digest=digest,
                correction=correction,
                replaces_memory_id=replaces_memory_id,
                revoke_older_grants=revoke_older_grants,
            )
            for grant in revoked:
                conn.execute(
                    "UPDATE grants SET state = 'revoked', revoked_at = ? WHERE grant_id = ?",
                    (ctx.occurred_at, grant["grant_id"]),
                )
                self._bump_epoch(conn, grant["agent_id"])
                ctx.record(
                    conn, "allowed", "revoked_by_owner", version=grant["version"],
                    grant_id=grant["grant_id"],
                )  # fmt: skip
            return {
                "proposal_id": proposal_id,
                "state": proposals.find(conn, ctx, proposal_id)["state"],
                "memory_id": memory_id,
                "version": version,
                "revoked_grants": [grant["grant_id"] for grant in revoked],
            }

    def reject_proposal(self, proposal_id: str) -> None:
        with self._operation("proposal.reject") as (conn, ctx):
            if proposals.find(conn, ctx, proposal_id)["state"] != "pending":
                raise Refusal("already_decided", "already_decided")
            proposals.decide(conn, ctx, proposal_id, "rejected")
            ctx.record(conn, "allowed", "rejected_by_owner")

    def delete_proposal(self, proposal_id: str) -> None:
        """Remove its text for good. A memory made from it stays."""
        with self._operation("proposal.delete") as (conn, ctx):
            proposals.find(conn, ctx, proposal_id)
            conn.execute("DELETE FROM proposals WHERE proposal_id = ?", (proposal_id,))
            ctx.record(conn, "allowed", "deleted_by_owner")

    # -- approvals -----------------------------------------------------------------

    def list_access_requests(self) -> list[dict[str, object]]:
        with self._operation("access.list") as (conn, ctx):
            ctx.record(conn, "allowed", "owner_access")
            rows = conn.execute(
                "SELECT r.*, a.name AS agent_name FROM access_requests r"
                " JOIN agents a ON a.agent_id = r.agent_id"
                " WHERE r.state = 'pending' ORDER BY r.created_at, r.access_request_id"
            ).fetchall()
            return [
                {
                    **_without(row, "declaration"),
                    "fields": json.loads(row["fields"]),
                    "cannot_approve": self._outdated(conn, row),
                }
                for row in rows
            ]

    @staticmethod
    def _outdated(conn: sqlite3.Connection, request: sqlite3.Row) -> str | None:
        """Why this request can never be approved, whatever else holds for it. The agent
        asked for the recipient declared at that time, and after a change it asks again."""
        agent = conn.execute(
            "SELECT * FROM agents WHERE agent_id = ?", (request["agent_id"],)
        ).fetchone()
        why = policy.ended_by(request, agent)
        if why is None and policy.provider_chain(conn, request["agent_id"]) is None:
            return "recipient_not_declared"
        return why

    def deny_access_request(self, access_request_id: str) -> None:
        with self._operation("access.deny") as (conn, ctx):
            row = self._pending_request(conn, access_request_id)
            ctx.memory_id, ctx.version = row["memory_id"], row["version"]
            self._decide_request(conn, ctx, access_request_id, "denied")
            ctx.record(conn, "allowed", "request_denied_by_owner")

    def proposal_from_request(self, access_request_id: str) -> GrantProposal:
        with self._operation("access.review") as (conn, ctx):
            row = self._pending_request(conn, access_request_id)
            ctx.memory_id, ctx.version = row["memory_id"], row["version"]
            self._still_asked(conn, row)
            ctx.record(conn, "allowed", "owner_access")
            return self.propose(
                agent_id=row["agent_id"],
                memory_id=row["memory_id"],
                version=row["version"],
                fields=json.loads(row["fields"]),
                purpose=row["purpose"],
                action=row["action"],
                recipient=row["recipient"],
                duration_seconds=row["duration_seconds"],
                access_request_id=access_request_id,
            )

    def propose(
        self,
        *,
        agent_id: str,
        memory_id: str,
        version: int,
        fields: Iterable[str],
        purpose: str,
        action: str = "read",
        recipient: str | None = None,
        duration_seconds: int,
        access_request_id: str | None = None,
    ) -> GrantProposal:
        """Fix the start and end time, so the preview shows the real expiry."""
        if not isinstance(duration_seconds, int) or not (
            0 < duration_seconds <= model.MAX_GRANT_SECONDS
        ):
            raise HearthError("invalid_request")
        start = self._clock()
        return GrantProposal(
            agent_id=agent_id,
            memory_id=memory_id,
            version=version,
            fields=tuple(fields),
            purpose=purpose,
            action=action,
            recipient=f"agent:{agent_id}" if recipient is None else recipient,
            not_before=format_time(start),
            expires_at=format_time(start + timedelta(seconds=duration_seconds)),
            access_request_id=access_request_id,
        )

    def preview_grant(self, proposal: GrantProposal) -> ApprovalPreview:
        with self._operation("grant.preview") as (conn, ctx):
            preview = self._preview(conn, ctx, proposal)
            ctx.record(conn, "allowed", "shown_to_owner")
            return preview

    def approve_grant(self, preview: ApprovalPreview) -> str:
        return self.approve_proposal(preview.proposal, preview.digest)

    def approve_proposal(self, proposal: GrantProposal, digest: str) -> str:
        """Create the grant, only if everything still matches what was shown."""
        with self._operation("grant.approve") as (conn, ctx):
            if proposal.access_request_id is not None:
                row = self._pending_request(conn, proposal.access_request_id)
                if not _asks_for(row, proposal):
                    raise Refusal("conflict", "request_mismatch")
                self._still_asked(conn, row)
            current = self._preview(conn, ctx, proposal)
            if current.digest != digest:
                raise Refusal("conflict", "changed_since_preview")
            proposal = current.proposal
            if proposal.access_request_id is not None:
                self._decide_request(conn, ctx, proposal.access_request_id, "approved")
            grant_id = model.new_id("grt")
            conn.execute(
                "INSERT INTO grants VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, NULL,"
                " (SELECT declaration FROM agents WHERE agent_id = ?2))",
                (
                    grant_id,
                    proposal.agent_id,
                    proposal.memory_id,
                    proposal.version,
                    current.scope,
                    json.dumps(proposal.fields),
                    proposal.purpose,
                    proposal.action,
                    proposal.recipient,
                    proposal.not_before,
                    proposal.expires_at,
                    ctx.occurred_at,
                    ctx.occurred_at,
                ),
            )
            self._bump_epoch(conn, proposal.agent_id)
            ctx.record(conn, "allowed", "approved_by_owner", grant_id=grant_id)
            return grant_id

    def _preview(
        self, conn: sqlite3.Connection, ctx: AuditContext, proposal: GrantProposal
    ) -> ApprovalPreview:
        memory = self._memory(conn, ctx, proposal.memory_id)
        ctx.version = model.positive(proposal.version)
        row = self._version(conn, proposal.memory_id, proposal.version)
        agent = self._agent(conn, ctx, proposal.agent_id)
        proposal = replace(proposal, fields=model.fields(proposal.fields))
        model.choice(proposal.action, model.ACTIONS)
        if not self._registered_purpose(conn, ctx, proposal.purpose):
            raise Refusal("not_found", "purpose_unregistered")
        for moment in (proposal.not_before, proposal.expires_at):
            _require_stored_time(moment)
        if proposal.expires_at <= max(ctx.occurred_at, proposal.not_before):
            raise Refusal("invalid_request", "expiry_not_in_future")

        model.require(model.is_recipient(proposal.recipient))
        own = f"agent:{proposal.agent_id}"
        if proposal.action == "read" and proposal.recipient != own:
            raise Refusal("invalid_request", "read_recipient_must_be_agent")
        if policy.provider_chain(conn, proposal.agent_id) is None:
            raise Refusal("recipient_not_declared", "recipient_not_declared")
        chain = policy.recipient_chain(conn, proposal.recipient)
        if chain is None:
            raise Refusal("not_found", "recipient_chain_unknown")
        ctx.recipient = proposal.recipient

        shown_chain: list[dict[str, object]] = []
        for party in chain:
            covered = (
                party == proposal.recipient
                or set(proposal.fields)
                <= policy.granted(
                    conn, proposal.agent_id, "disclose", proposal.purpose, party, ctx.occurred_at
                )
                .get((proposal.memory_id, proposal.version), policy.Coverage(frozenset(), ()))
                .fields
            )
            shown_chain.append(
                {
                    "recipient": party,
                    "covered_by": "this_approval"
                    if party == proposal.recipient
                    else ("existing_grant" if covered else "not_approved"),
                }
            )
        still_needed = self._still_needed(conn, proposal, ctx.occurred_at)
        view = _owner_view(memory, row)
        content = {name: view[name] for name in proposal.fields}
        digest = hashlib.sha256(
            json.dumps(
                [
                    vars(proposal),
                    agent["name"],
                    self._declarations(conn, proposal),
                    memory["scope"],
                    memory["current_version"],
                    content,
                    shown_chain,
                    still_needed,
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        return ApprovalPreview(
            proposal=proposal,
            agent_name=agent["name"],
            scope=memory["scope"],
            current_version=memory["current_version"],
            content=content,
            recipient_chain=shown_chain,
            still_needed=still_needed,
            digest=digest,
        )

    @staticmethod
    def _declarations(conn: sqlite3.Connection, proposal: GrantProposal) -> list[list[object]]:
        """Of the agent and of one that receives. Declaring back does not restore a preview."""
        rows = conn.execute(
            "SELECT agent_id, declaration FROM agents WHERE agent_id IN (?, ?) ORDER BY agent_id",
            (proposal.agent_id, proposal.recipient.removeprefix("agent:")),
        )
        return [list(row) for row in rows]

    @staticmethod
    def _still_asked(conn: sqlite3.Connection, request: sqlite3.Row) -> None:
        why = OwnerService._outdated(conn, request)
        if why == "recipient_not_declared":
            raise Refusal(why, why)
        if why is not None:
            raise Refusal("request_outdated", f"request_outdated_by_{why}")

    @staticmethod
    def _still_needed(conn: sqlite3.Connection, proposal: GrantProposal, now: str) -> list[str]:
        """Which other approval the agent needs before it gets all of these fields."""
        needed = {("read", f"agent:{proposal.agent_id}")}
        needed |= {
            ("disclose", party) for party in policy.provider_chain(conn, proposal.agent_id) or []
        }
        if proposal.action == "disclose":
            chain = policy.recipient_chain(conn, proposal.recipient) or []
            needed |= {("disclose", party) for party in chain}
        needed.discard((proposal.action, proposal.recipient))
        key, lacking = (proposal.memory_id, proposal.version), set()
        for action, party in needed:
            live = policy.granted(conn, proposal.agent_id, action, proposal.purpose, party, now)
            if key not in live or not set(proposal.fields) <= live[key].fields:
                lacking.add(action)
        return sorted(lacking, reverse=True)

    @staticmethod
    def _pending_request(conn: sqlite3.Connection, access_request_id: str) -> sqlite3.Row:
        model.require(model.is_id(access_request_id, "acc"))
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM access_requests WHERE access_request_id = ? AND state = 'pending'",
            (access_request_id,),
        ).fetchone()
        if row is None:
            raise Refusal("not_found", "request_not_pending")
        return row

    @staticmethod
    def _decide_request(
        conn: sqlite3.Connection, ctx: AuditContext, access_request_id: str, state: str
    ) -> None:
        conn.execute(
            "UPDATE access_requests SET state = ?, decided_at = ? WHERE access_request_id = ?",
            (state, ctx.occurred_at, access_request_id),
        )

    def list_grants(self) -> list[dict[str, object]]:
        with self._operation("grant.list") as (conn, ctx):
            ctx.record(conn, "allowed", "owner_access")
            rows = conn.execute("SELECT * FROM grants ORDER BY created_at, grant_id").fetchall()
            worth = _GrantWorth(conn, ctx.occurred_at)
            return [
                {**_without(row, "declaration"), "fields": json.loads(row["fields"]), **worth(row)}
                for row in rows
            ]

    def revoke_grant(self, grant_id: str) -> None:
        """Returns only after the revocation is on disk. Repeating it is harmless."""
        with self._operation("grant.revoke") as (conn, ctx):
            model.require(model.is_id(grant_id, "grt"))
            row = conn.execute("SELECT * FROM grants WHERE grant_id = ?", (grant_id,)).fetchone()
            if row is None:
                raise Refusal("not_found", "grant_missing")
            ctx.memory_id, ctx.version = row["memory_id"], row["version"]
            ctx.purpose, ctx.recipient = row["purpose"], row["recipient"]
            if row["state"] != "active":
                ctx.record(conn, "allowed", "already_inactive", grant_id=grant_id)
                return
            conn.execute(
                "UPDATE grants SET state = 'revoked', revoked_at = ? WHERE grant_id = ?",
                (ctx.occurred_at, grant_id),
            )
            self._bump_epoch(conn, row["agent_id"])
            ctx.record(conn, "allowed", "revoked_by_owner", grant_id=grant_id)

    def read_audit(self, *, after: int = 0, limit: int = 1000) -> list[dict[str, object]]:
        with self._operation("audit.read") as (conn, ctx):
            rows = conn.execute(
                "SELECT * FROM audit_events WHERE seq > ? ORDER BY seq LIMIT ?", (after, limit)
            ).fetchall()
            ctx.record(conn, "allowed", "owner_access")
            return [dict(row) for row in rows]

    # -- transfer --------------------------------------------------------------------

    def authorize_source_root(
        self, *, root_label: str, path: str, scope: str, kind: str = "project_context"
    ) -> None:
        """Allow one folder to be scanned. A label keeps its path and scope for good."""
        with self._operation("source.authorize") as (conn, ctx):
            model.scope(root_label)
            model.text(path, 4096)
            model.require(PurePath(path).is_absolute())
            wanted = (path, model.scope(scope), model.choice(kind, model.KINDS))
            row = conn.execute(
                "SELECT * FROM source_roots WHERE root_label = ?", (root_label,)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO source_roots VALUES (?, ?, ?, ?, ?, NULL)",
                    (root_label, *wanted, ctx.occurred_at),
                )
            elif (row["path"], row["scope"], row["kind"]) != wanted:
                raise Refusal("conflict", "source_root_differs")
            else:
                conn.execute(
                    "UPDATE source_roots SET authorized_at = ?, revoked_at = NULL"
                    " WHERE root_label = ?",
                    (ctx.occurred_at, root_label),
                )
            ctx.record(conn, "allowed", "authorized_by_owner")

    def revoke_source_root(self, root_label: str) -> None:
        """Stop further scans. Already imported memories stay."""
        with self._operation("source.revoke") as (conn, ctx):
            self._source_root(conn, root_label)
            conn.execute(
                "UPDATE source_roots SET revoked_at = ? WHERE root_label = ?",
                (ctx.occurred_at, root_label),
            )
            ctx.record(conn, "allowed", "revoked_by_owner")

    def source_root_path(self, root_label: str) -> str:
        """The authorised path. Must be asked before any file is touched."""
        with self._operation("source.open") as (conn, ctx):
            path: str = self._source_root(conn, root_label)["path"]
            ctx.record(conn, "allowed", "source_root_authorized")
            return path

    @staticmethod
    def _source_root(conn: sqlite3.Connection, root_label: str) -> sqlite3.Row:
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM source_roots WHERE root_label = ? AND revoked_at IS NULL",
            (model.scope(root_label),),
        ).fetchone()
        if row is None:
            raise Refusal("forbidden", "source_root_not_authorized")
        return row

    def import_markdown(
        self, *, root_label: str, records: Iterable[MarkdownRecord | ScanIssue]
    ) -> transfer.ScanReport:
        """Diff a scan against stored sources and apply it in one transaction."""
        items = list(records)  # file access finishes before the lock is taken
        with self._operation("source.import") as (conn, ctx):
            root = self._source_root(conn, root_label)
            report = transfer.apply_scan(
                conn,
                ctx,
                root_label=root_label,
                scope=root["scope"],
                kind=root["kind"],
                items=items,
            )
            ctx.record(conn, "allowed", "import_applied")
            return report

    def export_snapshot(self) -> PortableSnapshot:
        with self._operation("archive.export") as (conn, ctx):
            snapshot = transfer.build_snapshot(conn, ctx.occurred_at)
            ctx.record(conn, "released", "owner_access")
            return snapshot

    def import_snapshot(self, snapshot: PortableSnapshot) -> transfer.SnapshotReport:
        """Merge a snapshot in one transaction. Imported grants stay inactive."""
        with self._operation("archive.import") as (conn, ctx):
            report = transfer.apply_snapshot(conn, snapshot)
            ctx.record(conn, "allowed", "import_applied")
            return report


def _without(row: sqlite3.Row, name: str) -> dict[str, object]:
    return {key: value for key, value in dict(row).items() if key != name}


class _GrantWorth:
    """Whether a grant gives access now, and what the owner can do if it does not."""

    def __init__(self, conn: sqlite3.Connection, now: str) -> None:
        self._conn, self._now = conn, now
        self._live: dict[tuple[str, ...], dict[policy.Key, policy.Coverage]] = {}
        self._agents = {row["agent_id"]: row for row in conn.execute("SELECT * FROM agents")}

    def __call__(self, row: sqlite3.Row) -> dict[str, object]:
        needed = self._needed(row)
        return {
            "gives_access": needed == [],
            "still_needed": needed or [],
            "ended_by": policy.ended_by(row, self._agents[row["agent_id"]])
            if row["state"] == "active"
            else None,
        }

    def _needed(self, row: sqlite3.Row) -> list[str] | None:
        """None if nothing can be done with this grant any more."""
        agent = self._agents[row["agent_id"]]
        if (
            row["state"] != "active"
            or row["expires_at"] <= self._now
            or agent["status"] != "active"
        ):
            return None
        provider = agent["model_provider"]
        if policy.provider_chain(self._conn, row["agent_id"]) is None:
            return ["declare_recipient", "approve_again"]
        if row["declaration"] != agent["declaration"]:
            return ["approve_again"]
        chain = policy.recipient_chain(self._conn, row["recipient"])
        if chain is None:
            return ["declare_recipient"]
        parties = {("read", f"agent:{row['agent_id']}"), ("disclose", provider)}
        if row["action"] == "disclose":
            parties |= {("disclose", party) for party in chain}
        own = common = frozenset(json.loads(row["fields"]))
        missing = set()
        for action, party in parties:
            covered = self._fields(row, action, party)
            common &= covered
            if not own & covered:
                missing.add(action)
        if not common and not missing:  # each covers something, but nothing is in all
            missing.add("disclose")
        return sorted(missing, reverse=True)

    def _fields(self, row: sqlite3.Row, action: str, party: str) -> frozenset[str]:
        about = (row["agent_id"], action, row["purpose"], party)
        if about not in self._live:
            self._live[about] = policy.granted(self._conn, *about, self._now)
        found = self._live[about].get((row["memory_id"], row["version"]))
        return found.fields if found else frozenset()


def _owner_view(memory: sqlite3.Row, row: sqlite3.Row) -> dict[str, object]:
    superseded = row["superseded_by"] is not None
    return {
        "memory_id": row["memory_id"],
        "version": row["version"],
        "current_version": memory["current_version"],
        "scope": memory["scope"],
        "kind": row["kind"],
        "title": row["title"],
        "body": row["body"],
        "evidence": row["evidence"],
        "occurred_at": row["occurred_at"],
        "author": f"{row['author_kind']}:{row['author_id']}",
        "assertion_status": "superseded" if superseded else row["asserted_status"],
        "asserted_status": row["asserted_status"],
        "superseded_by": row["superseded_by"],
        "created_at": row["created_at"],
    }


def _require_stored_time(value: str) -> None:
    """Grant times are compared as text, so only the exact stored format is safe."""
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        raise model.invalid() from None
    model.require(format_time(parsed) == value)


def _asks_for(row: sqlite3.Row, proposal: GrantProposal) -> bool:
    """An approval gives exactly what was requested, for as long as was requested."""
    names = ("agent_id", "memory_id", "version", "purpose", "action", "recipient")
    try:
        start, end = (
            datetime.fromisoformat(at) for at in (proposal.not_before, proposal.expires_at)
        )
        return (
            all(row[name] == getattr(proposal, name) for name in names)
            and set(json.loads(row["fields"])) == set(proposal.fields)
            and end - start == timedelta(seconds=row["duration_seconds"])
        )
    except (TypeError, ValueError):  # not even a time, or without its offset
        return False
