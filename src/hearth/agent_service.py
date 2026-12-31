"""Everything an agent can do. There is no approval, grant or confirm method here."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import NoReturn

from . import model, policy, search
from .audit import AuditContext
from .core import Content, Service, insert_memory, insert_version, validated_content
from .errors import Refusal


@dataclass(frozen=True)
class PreparedDelivery:
    """An authorised but undelivered retrieval. It never holds content."""

    agent_id: str
    grant_epoch: int
    action: str
    memory_id: str
    version: int
    fields: tuple[str, ...]
    purpose: str
    recipient: str


def _field_values(
    row: sqlite3.Row, names: frozenset[str] | tuple[str, ...]
) -> dict[str, str | None]:
    # Supersession is not shown: it would reveal a newer version the agent
    # has no grant for.
    values: dict[str, str | None] = {
        "title": row["title"],
        "body": row["body"],
        "kind": row["kind"],
        "assertion_status": row["asserted_status"],
        "evidence": row["evidence"],
        "occurred_at": row["occurred_at"],
        "author": row["author_kind"]
        if row["author_kind"] != "agent"
        else f"agent:{row['author_id']}",
    }
    return {name: values[name] for name in model.FIELDS if name in names}


class AgentService(Service):
    principal_kind = "agent"

    # -- writing -----------------------------------------------------------

    def add_memory(
        self,
        *,
        scope: str,
        kind: str,
        title: str,
        body: str,
        assertion: str = "agent_claim",
        evidence: str | None = None,
        occurred_at: str | None = None,
    ) -> dict[str, object]:
        with self._operation("memory.add") as (conn, ctx):
            content = validated_content(
                kind=kind, title=title, body=body, evidence=evidence, occurred_at=occurred_at
            )
            self._check_assertion(assertion)
            self._check_write_scope(conn, ctx, model.scope(scope))
            memory_id = insert_memory(conn, scope, ctx.principal_id, ctx.occurred_at)
            self._append(conn, ctx, memory_id, 1, assertion, content)
            return self._written(ctx, memory_id, 1, assertion)

    def update_memory(
        self,
        *,
        memory_id: str,
        expected_version: int,
        kind: str,
        title: str,
        body: str,
        assertion: str = "agent_claim",
        evidence: str | None = None,
        occurred_at: str | None = None,
    ) -> dict[str, object]:
        with self._operation("memory.update") as (conn, ctx):
            model.require(model.is_id(memory_id, "mem"))
            ctx.memory_id = memory_id
            ctx.version = model.positive(expected_version)
            content = validated_content(
                kind=kind, title=title, body=body, evidence=evidence, occurred_at=occurred_at
            )
            self._check_assertion(assertion)
            row = conn.execute(
                "SELECT scope, current_version FROM memories"
                " WHERE memory_id = ? AND writer_agent_id = ?",
                (memory_id, ctx.principal_id),
            ).fetchone()
            if row is None:
                raise Refusal("not_found", "not_writable_by_agent")
            self._check_write_scope(conn, ctx, row["scope"])
            if row["current_version"] != expected_version:
                raise Refusal("version_conflict", "stale_expected_version")
            version = expected_version + 1
            self._append(conn, ctx, memory_id, version, assertion, content)
            return self._written(ctx, memory_id, version, assertion)

    @staticmethod
    def _check_assertion(assertion: str) -> None:
        if assertion not in model.AGENT_ASSERTIONS:
            raise Refusal("forbidden", "agent_cannot_confirm")

    @staticmethod
    def _check_write_scope(conn: sqlite3.Connection, ctx: AuditContext, scope: str) -> None:
        if not conn.execute(
            "SELECT 1 FROM agent_write_scopes WHERE agent_id = ? AND scope = ?",
            (ctx.principal_id, scope),
        ).fetchone():
            raise Refusal("forbidden", "scope_not_writable")

    @staticmethod
    def _append(
        conn: sqlite3.Connection,
        ctx: AuditContext,
        memory_id: str,
        version: int,
        assertion: str,
        content: Content,
    ) -> None:
        insert_version(
            conn,
            memory_id=memory_id,
            version=version,
            author=("agent", ctx.principal_id),
            status=assertion,
            now=ctx.occurred_at,
            **content,
        )
        ctx.record(conn, "allowed", assertion, memory_id=memory_id, version=version)

    @staticmethod
    def _written(
        ctx: AuditContext, memory_id: str, version: int, assertion: str
    ) -> dict[str, object]:
        return {
            "request_id": ctx.request_id,
            "memory_id": memory_id,
            "version": version,
            "assertion_status": assertion,
        }

    # -- reading one version -------------------------------------------------

    def prepare_read(
        self, *, memory_id: str, version: int, fields: list[str], purpose: str
    ) -> PreparedDelivery:
        """Authorise a read by this agent. Returns no content."""
        return self._prepare("read", memory_id, version, fields, purpose, None)

    def prepare_disclosure(
        self, *, memory_id: str, version: int, fields: list[str], purpose: str, recipient: str
    ) -> PreparedDelivery:
        """Authorise passing fields to another recipient. Returns no content."""
        return self._prepare("disclose", memory_id, version, fields, purpose, recipient)

    def _prepare(
        self,
        action: str,
        memory_id: str,
        version: int,
        fields: list[str],
        purpose: str,
        recipient: str | None,
    ) -> PreparedDelivery:
        with self._operation(f"memory.{action}.prepare") as (conn, ctx):
            model.require(model.is_id(memory_id, "mem"))
            ctx.memory_id = memory_id
            ctx.version = model.positive(version)
            names = model.fields(fields)
            target = f"agent:{ctx.principal_id}" if action == "read" else recipient
            if not model.is_recipient(target):
                raise model.invalid()
            self._authorize(conn, ctx, action, memory_id, version, names, purpose, target)
            ctx.record(conn, "allowed", "authorized")
            return PreparedDelivery(
                agent_id=ctx.principal_id,
                grant_epoch=self._epoch(conn, ctx),
                action=action,
                memory_id=memory_id,
                version=version,
                fields=names,
                purpose=purpose,
                recipient=target,
            )

    def deliver(self, prepared: PreparedDelivery) -> dict[str, object]:
        """The delivery gate: re-check everything, then load and release content.

        Revocation takes the same write lock, so it either commits before this
        check, which then fails, or after the release has been audited.
        """
        with self._operation(f"memory.{prepared.action}.deliver") as (conn, ctx):
            ctx.memory_id, ctx.version = prepared.memory_id, prepared.version
            if prepared.agent_id != ctx.principal_id:
                raise Refusal("not_found", "prepared_for_other_agent")
            coverage = self._authorize(
                conn,
                ctx,
                prepared.action,
                prepared.memory_id,
                prepared.version,
                prepared.fields,
                prepared.purpose,
                prepared.recipient,
            )
            if self._epoch(conn, ctx) != prepared.grant_epoch:
                raise Refusal("not_found", "grant_epoch_changed")
            row = self._load(conn, (prepared.memory_id, prepared.version))
            for grant_id in coverage.grant_ids:
                ctx.record(conn, "released", "grant_valid", grant_id=grant_id)
            return {
                "request_id": ctx.request_id,
                "memory_id": prepared.memory_id,
                "version": prepared.version,
                "purpose": prepared.purpose,
                "recipient": prepared.recipient,
                "fields": _field_values(row, prepared.fields),
            }

    def _authorize(
        self,
        conn: sqlite3.Connection,
        ctx: AuditContext,
        action: str,
        memory_id: str,
        version: int,
        fields: tuple[str, ...],
        purpose: str,
        recipient: str,
    ) -> policy.Coverage:
        """Every failure looks the same to the agent: ``not_found``."""
        purpose_known = self._registered_purpose(conn, ctx, purpose)
        if recipient == f"agent:{ctx.principal_id}" or policy.recipient_chain(conn, recipient):
            ctx.recipient = recipient
        if not purpose_known:
            raise Refusal("not_found", "purpose_unregistered")
        now = ctx.occurred_at
        if action == "read":
            allowed, reason = policy.readable(conn, ctx.principal_id, purpose, now)
        else:
            allowed, reason = policy.disclosable(conn, ctx.principal_id, purpose, recipient, now)
        coverage = allowed.get((memory_id, version))
        if coverage is None:
            raise Refusal(
                "not_found",
                policy.explain_missing(
                    conn, ctx.principal_id, memory_id, version, purpose, now, reason
                ),
            )
        if not set(fields) <= coverage.fields:
            raise Refusal("not_found", "field_not_granted")
        return coverage

    @staticmethod
    def _epoch(conn: sqlite3.Connection, ctx: AuditContext) -> int:
        epoch: int = conn.execute(
            "SELECT grant_epoch FROM agents WHERE agent_id = ?", (ctx.principal_id,)
        ).fetchone()[0]
        return epoch

    @staticmethod
    def _load(conn: sqlite3.Connection, key: policy.Key) -> sqlite3.Row:
        row: sqlite3.Row = conn.execute(
            "SELECT * FROM memory_versions WHERE memory_id = ? AND version = ?", key
        ).fetchone()
        return row

    # -- search and listing --------------------------------------------------

    def search_memories(
        self,
        *,
        query: str,
        purpose: str,
        scope: str | None = None,
        limit: int = 10,
        cursor: str | None = None,
    ) -> dict[str, object]:
        """Match inside the authorised set only, then rank, count and page it."""
        return self._browse("memory.search", query, purpose, scope, limit, cursor)

    def list_memories(
        self,
        *,
        purpose: str,
        scope: str | None = None,
        limit: int = 10,
        cursor: str | None = None,
    ) -> dict[str, object]:
        return self._browse("memory.list", None, purpose, scope, limit, cursor)

    def _browse(
        self,
        action: str,
        query: str | None,
        purpose: str,
        scope: str | None,
        limit: int,
        cursor: str | None,
    ) -> dict[str, object]:
        with self._operation(action) as (conn, ctx):
            terms: list[str] = []
            if query is not None:
                terms = search.query_terms(model.text(query, model.MAX_QUERY))
                model.require(bool(terms))
            if scope is not None:
                model.scope(scope)
            model.require(model.positive(limit) <= model.MAX_PAGE)
            ctx.recipient = f"agent:{ctx.principal_id}"

            allowed: dict[policy.Key, policy.Coverage] = {}
            reason = "purpose_unregistered"
            if self._registered_purpose(conn, ctx, purpose):
                allowed, reason = policy.readable(conn, ctx.principal_id, purpose, ctx.occurred_at)

            matches = []
            for key, coverage in allowed.items():
                row = self._load(conn, key)
                if (
                    scope is not None
                    and scope
                    != conn.execute(
                        "SELECT scope FROM memories WHERE memory_id = ?", (key[0],)
                    ).fetchone()[0]
                ):
                    continue
                visible = _field_values(row, coverage.fields)
                # Only granted fields are matched, or a query could probe the rest.
                score = search.match_score(terms, visible.get("title"), visible.get("body"))
                if score is not None:
                    matches.append((score, row["created_at"], key, coverage, visible))
            matches.sort(key=lambda item: item[2])
            matches.sort(key=lambda item: item[1], reverse=True)
            matches.sort(key=lambda item: item[0], reverse=True)

            # The cursor covers only what this caller can already see.
            digest = hashlib.sha256(
                json.dumps([action, terms, purpose, scope, [item[2] for item in matches]]).encode()
            ).hexdigest()[:32]
            offset = _decode_cursor(cursor, digest) if cursor is not None else 0
            page = matches[offset : offset + limit]

            items = []
            for _, _, (memory_id, version), coverage, visible in page:
                body = visible.pop("body", None)
                if body is not None:
                    visible["snippet"] = search.snippet(terms, body)
                items.append({"memory_id": memory_id, "version": version, "fields": visible})
                for grant_id in coverage.grant_ids:
                    ctx.record(
                        conn,
                        "released",
                        "grant_valid",
                        memory_id=memory_id,
                        version=version,
                        grant_id=grant_id,
                    )
            if allowed:
                ctx.record(conn, "allowed", "authorized_set_evaluated")
            else:
                ctx.record(conn, "denied", reason)
            following = offset + limit
            return {
                "request_id": ctx.request_id,
                "total": len(matches),
                "items": items,
                "next_cursor": _encode_cursor(following, digest)
                if following < len(matches)
                else None,
            }

    # -- asking the owner ------------------------------------------------------

    def request_access(
        self,
        *,
        memory_id: str,
        version: int,
        fields: list[str],
        purpose: str,
        action: str = "read",
        recipient: str | None = None,
        duration_seconds: int = 86_400,
    ) -> dict[str, object]:
        """Record a request for the owner. It grants nothing.

        The reply is the same whether or not the target exists.
        """
        with self._operation("access.request") as (conn, ctx):
            model.require(model.is_id(memory_id, "mem"))
            ctx.memory_id = memory_id
            ctx.version = model.positive(version)
            names = model.fields(fields)
            model.choice(action, model.ACTIONS)
            model.require(model.positive(duration_seconds) <= model.MAX_GRANT_SECONDS)
            own = f"agent:{ctx.principal_id}"
            target = own if recipient is None and action == "read" else recipient
            if not model.is_recipient(target):
                raise model.invalid()
            if action == "read" and target != own:
                raise Refusal("forbidden", "agent_cannot_delegate")
            self._registered_purpose(conn, ctx, purpose)
            pending = conn.execute(
                "SELECT COUNT(*) FROM access_requests WHERE agent_id = ? AND state = 'pending'",
                (ctx.principal_id,),
            ).fetchone()[0]
            if pending >= model.MAX_PENDING_REQUESTS:
                raise Refusal("limit_exceeded", "too_many_pending_requests")
            access_request_id = model.new_id("acc")
            conn.execute(
                "INSERT INTO access_requests"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, NULL)",
                (
                    access_request_id,
                    ctx.principal_id,
                    memory_id,
                    version,
                    json.dumps(names),
                    purpose,
                    action,
                    target,
                    duration_seconds,
                    ctx.occurred_at,
                ),
            )
            ctx.record(conn, "allowed", "request_recorded")
            return {
                "request_id": ctx.request_id,
                "access_request_id": access_request_id,
                "status": "recorded",
            }

    # -- transport hooks ---------------------------------------------------------

    def reject(self, code: str, reason: str) -> NoReturn:
        """Audit a call that the transport refused before it reached a use case."""
        with self._operation("tool.call"):
            raise Refusal(code, reason)
        raise AssertionError("a refusal always raises")

    def check(self) -> None:
        """Fail unless the credential, policy store and audit log are usable."""
        with self._operation("session.start") as (conn, ctx):
            ctx.record(conn, "allowed", "authenticated")


def _encode_cursor(offset: int, digest: str) -> str:
    return base64.urlsafe_b64encode(f"{offset}.{digest}".encode()).decode()


def _decode_cursor(cursor: str, digest: str) -> int:
    try:
        offset, _, bound = base64.urlsafe_b64decode(cursor.encode()).decode().partition(".")
        position = int(offset)
    except (ValueError, UnicodeError, AttributeError):
        raise model.invalid("cursor_invalid") from None
    if bound != digest or position < 0:
        raise model.invalid("cursor_invalid")
    return position
