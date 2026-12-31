"""Everything an agent can do. There is no approval, grant or confirm method here."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import NoReturn

from . import matching, model, policy, proposals, search
from .audit import AuditContext
from .core import Service, validated_content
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


# What the caller may see of each version, with the time it was created.
Visible = dict[policy.Key, tuple[str, dict[str, str | None]]]
Match = tuple[float, str, policy.Key, list[str]]  # score, created, which, words it lacks


def _newer(
    allowed: dict[policy.Key, policy.Coverage], key: policy.Key, fields: frozenset[str]
) -> int | None:
    """The newest later version this caller may receive now, with a field in common."""
    memory_id, version = key
    later = [
        other
        for (item, other), coverage in allowed.items()
        if item == memory_id and other > version and coverage.fields & fields
    ]
    return max(later, default=None)


def _partial(query: str, visible: Visible) -> list[Match]:
    """Those that contain a part of the query, without the ones far behind the best."""
    found: list[Match] = []
    for key, (created, values) in visible.items():
        text = "\n".join(values.get(name) or "" for name in ("title", "body"))
        share, lacks = matching.coverage(query, text)
        if share > 0:
            found.append((share, created, key, lacks))
    best = max((share for share, *_ in found), default=0.0)
    return [item for item in found if item[0] >= best / 2]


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
    _refused_action = "tool.call"

    # -- proposing ---------------------------------------------------------

    def refuse_write(self, action: str) -> NoReturn:
        """The one answer to every direct write, whatever it names. Nothing is looked up."""
        with self._operation(action):
            raise Refusal("propose_instead", "direct_write_removed")
        raise AssertionError("a refusal always raises")

    def propose_memory(
        self,
        *,
        scope: str,
        kind: str,
        title: str,
        body: str,
        evidence: str | None = None,
        occurred_at: str | None = None,
    ) -> dict[str, object]:
        """Ask the owner to remember something. The reply never says what already exists."""
        with self._operation("proposal.create") as (conn, ctx):
            if not proposals.may_propose(conn, ctx.principal_id):
                raise Refusal("forbidden", "proposing_not_allowed")
            content = validated_content(
                kind=kind, title=title, body=body, evidence=evidence, occurred_at=occurred_at
            )
            if not proposals.may_propose(conn, ctx.principal_id, model.scope(scope)):
                raise Refusal("forbidden", "scope_not_proposable")
            proposals.record(conn, ctx, scope=scope, target=None, content=content)
            return {"request_id": ctx.request_id, "status": "waits_for_owner"}

    def propose_update(
        self,
        *,
        memory_id: str,
        base_version: int,
        kind: str,
        title: str,
        body: str,
        evidence: str | None = None,
        occurred_at: str | None = None,
        purpose: str | None = None,
    ) -> dict[str, object]:
        """Ask the owner to change a memory whose named version this agent can read now."""
        with self._operation("proposal.create") as (conn, ctx):
            if not proposals.may_propose(conn, ctx.principal_id):
                raise Refusal("forbidden", "proposing_not_allowed")
            model.require(model.is_id(memory_id, "mem"))
            ctx.memory_id = memory_id
            ctx.version = model.positive(base_version)
            content = validated_content(
                kind=kind, title=title, body=body, evidence=evidence, occurred_at=occurred_at
            )
            own = f"agent:{ctx.principal_id}"
            self._authorize(conn, ctx, "read", memory_id, base_version, (), purpose, own)
            scope = conn.execute(
                "SELECT scope FROM memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()["scope"]
            if not proposals.may_propose(conn, ctx.principal_id, scope):
                raise Refusal("forbidden", "scope_not_proposable")
            target = (memory_id, base_version)
            proposals.record(conn, ctx, scope=scope, target=target, content=content)
            return {"request_id": ctx.request_id, "status": "waits_for_owner"}

    def profile(self) -> dict[str, object]:
        """The agent's own registration, and nothing about any memory."""
        with self._operation("agent.profile") as (conn, ctx):
            row = conn.execute(
                "SELECT name, model_provider, purpose, may_request_access FROM agents"
                " WHERE agent_id = ?",
                (ctx.principal_id,),
            ).fetchone()
            scopes = conn.execute(
                "SELECT scope FROM agent_propose_scopes WHERE agent_id = ? ORDER BY scope",
                (ctx.principal_id,),
            ).fetchall()
            ctx.record(conn, "allowed", "own_registration")
            return {
                "request_id": ctx.request_id,
                "name": row["name"],
                "declared_provider": row["model_provider"],
                "purpose": row["purpose"],
                "propose_scopes": [scope["scope"] for scope in scopes],
                "may_request_access": bool(row["may_request_access"]),
            }

    # -- reading one version -------------------------------------------------

    def prepare_read(
        self,
        *,
        memory_id: str,
        version: int,
        fields: list[str] | None = None,
        purpose: str | None = None,
        before_upgrade: bool = False,
    ) -> PreparedDelivery:
        """Authorise a read by this agent: of the fields named, or of all it may receive.

        Returns no content. One named field that is not granted refuses the whole read,
        without saying which fields are. With ``before_upgrade`` it is always refused, and
        only the reason tells whether the approvals of that time still stand."""
        if before_upgrade:
            self._refuse_as_before_upgrade(memory_id, version, fields, purpose)
        return self._prepare("read", memory_id, version, fields, purpose, None)

    def _refuse_as_before_upgrade(
        self, memory_id: str, version: int, fields: list[str] | None, purpose: str | None
    ) -> NoReturn:
        """Whether the approvals from before the upgrade still stand, apart from the upgrade
        and whatever was approved since: ``approval_ended`` if so, else ``not_found``.

        Never content, and only Ember, which has answers from that time, gets the first."""
        with self._operation("memory.read.prepare") as (conn, ctx):
            model.require(model.is_id(memory_id, "mem"))
            ctx.memory_id, ctx.version = memory_id, model.positive(version)
            names = model.fields(fields or [])
            ctx.recipient = f"agent:{ctx.principal_id}"
            known = self._purpose_of(conn, ctx, purpose)
            key = (memory_id, version)
            if known is not None and policy.ended_by_upgrade(
                conn, ctx.principal_id, key, names, known, ctx.occurred_at
            ):
                raise Refusal("approval_ended", "approval_ended_by_upgrade")
            raise Refusal("not_found", "no_approval_before_upgrade")
        raise AssertionError("a refusal always raises")

    def prepare_disclosure(
        self,
        *,
        memory_id: str,
        version: int,
        fields: list[str],
        recipient: str,
        purpose: str | None = None,
    ) -> PreparedDelivery:
        """Authorise passing fields to another recipient. Returns no content."""
        return self._prepare("disclose", memory_id, version, fields, purpose, recipient)

    def _prepare(
        self,
        action: str,
        memory_id: str,
        version: int,
        fields: list[str] | None,
        purpose: str | None,
        recipient: str | None,
    ) -> PreparedDelivery:
        with self._operation(f"memory.{action}.prepare") as (conn, ctx):
            model.require(model.is_id(memory_id, "mem"))
            ctx.memory_id = memory_id
            ctx.version = model.positive(version)
            names = () if fields is None else model.fields(fields)
            target = f"agent:{ctx.principal_id}" if action == "read" else recipient
            if not model.is_recipient(target):
                raise model.invalid()
            allowed, known = self._authorize(
                conn, ctx, action, memory_id, version, names, purpose, target
            )
            if fields is None:
                granted = allowed[(memory_id, version)].fields
                names = tuple(name for name in model.FIELDS if name in granted)
            ctx.record(conn, "allowed", "authorized")
            return PreparedDelivery(
                agent_id=ctx.principal_id,
                grant_epoch=self._epoch(conn, ctx),
                action=action,
                memory_id=memory_id,
                version=version,
                fields=names,
                purpose=known,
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
            allowed, _ = self._authorize(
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
            key = (prepared.memory_id, prepared.version)
            row = self._load(conn, key)
            for grant_id in allowed[key].grant_ids:
                ctx.record(conn, "released", "grant_valid", grant_id=grant_id)
            return {
                "request_id": ctx.request_id,
                "memory_id": prepared.memory_id,
                "version": prepared.version,
                "newer_shared_version": _newer(allowed, key, frozenset(prepared.fields)),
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
        purpose: str | None,
        recipient: str,
    ) -> tuple[dict[policy.Key, policy.Coverage], str]:
        """All that is allowed, and the purpose used. Every failure looks the same to the
        agent: ``not_found``. Only Ember is told if nothing but an upgrade is in the way."""
        purpose = self._purpose_of(conn, ctx, purpose)
        if recipient == f"agent:{ctx.principal_id}" or policy.recipient_chain(conn, recipient):
            ctx.recipient = recipient
        if purpose is None:
            raise Refusal("not_found", "purpose_unregistered")
        now = ctx.occurred_at
        if action == "read":
            allowed, reason = policy.readable(conn, ctx.principal_id, purpose, now)
        else:
            allowed, reason = policy.disclosable(conn, ctx.principal_id, purpose, recipient, now)
        coverage = allowed.get((memory_id, version))
        if (
            (coverage is None or not set(fields) <= coverage.fields)
            and action == "read"
            and policy.ended_by_upgrade(
                conn, ctx.principal_id, (memory_id, version), fields, purpose, now
            )
        ):
            raise Refusal("approval_ended", "approval_ended_by_upgrade")
        if coverage is None:
            raise Refusal(
                "not_found",
                policy.explain_missing(
                    conn, ctx.principal_id, memory_id, version, purpose, now, reason
                ),
            )
        if not set(fields) <= coverage.fields:
            raise Refusal("not_found", "field_not_granted")
        return allowed, purpose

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
        purpose: str | None = None,
        scope: str | None = None,
        limit: int = 10,
        cursor: str | None = None,
        match: str = "all",
    ) -> dict[str, object]:
        """Match inside the authorised set only, then rank, count and page it.

        With ``match`` "any", and only if nothing contains every word, come those that
        contain a part, each with the words it lacks.
        """
        return self._browse("memory.search", query, purpose, scope, limit, cursor, match)

    def list_memories(
        self,
        *,
        purpose: str | None = None,
        scope: str | None = None,
        limit: int = 10,
        cursor: str | None = None,
    ) -> dict[str, object]:
        return self._browse("memory.list", None, purpose, scope, limit, cursor)

    def _browse(
        self,
        action: str,
        query: str | None,
        purpose: str | None,
        scope: str | None,
        limit: int,
        cursor: str | None,
        match: str = "all",
    ) -> dict[str, object]:
        with self._operation(action) as (conn, ctx):
            terms: list[str] = []
            if query is not None:
                terms = search.query_terms(model.text(query, model.MAX_QUERY))
                model.require(bool(terms))
            if scope is not None:
                model.scope(scope)
            model.require(model.positive(limit) <= model.MAX_PAGE)
            partial = model.choice(match, ("all", "any")) == "any"
            ctx.recipient = f"agent:{ctx.principal_id}"

            allowed: dict[policy.Key, policy.Coverage] = {}
            reason = "purpose_unregistered"
            purpose = self._purpose_of(conn, ctx, purpose)
            if purpose is not None:
                allowed, reason = policy.readable(conn, ctx.principal_id, purpose, ctx.occurred_at)

            visible: Visible = {}
            for key, coverage in allowed.items():
                if scope is None or scope == self._scope(conn, key):
                    row = self._load(conn, key)
                    visible[key] = row["created_at"], _field_values(row, coverage.fields)
            # Only granted fields are matched, or a query could probe the rest.
            matches: list[Match] = []
            for key, (created, values) in visible.items():
                score = search.match_score(terms, values.get("title"), values.get("body"))
                if score is not None:
                    matches.append((score, created, key, []))
            if partial and not matches and query is not None:
                matches = _partial(query, visible)
                terms = [search.normalize(piece) for piece in matching.pieces(query)]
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
            for _, _, key, lacks in page:
                (memory_id, version), coverage = key, allowed[key]
                values = dict(visible[key][1])
                body = values.pop("body", None)
                if body is not None:
                    values["snippet"] = search.snippet(terms, body)
                items.append(
                    {
                        "memory_id": memory_id,
                        "version": version,
                        "newer_shared_version": _newer(allowed, key, coverage.fields),
                        "fields": values,
                        **({"lacks": lacks} if partial else {}),
                    }
                )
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

    @staticmethod
    def _scope(conn: sqlite3.Connection, key: policy.Key) -> str:
        scope: str = conn.execute(
            "SELECT scope FROM memories WHERE memory_id = ?", (key[0],)
        ).fetchone()[0]
        return scope

    # -- asking the owner ------------------------------------------------------

    def request_access(
        self,
        *,
        memory_id: str,
        version: int,
        fields: list[str],
        purpose: str | None = None,
        action: str = "read",
        recipient: str | None = None,
        duration_seconds: int = 86_400,
    ) -> dict[str, object]:
        """Record a request for the owner, if this agent may ask at all. It grants nothing.

        The reply is the same whether or not the target exists.
        """
        with self._operation("access.request") as (conn, ctx):
            if not conn.execute(
                "SELECT may_request_access FROM agents WHERE agent_id = ?", (ctx.principal_id,)
            ).fetchone()[0]:
                raise Refusal("forbidden", "requesting_not_allowed")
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
            if purpose is None:  # an unregistered one is kept as asked; none at all cannot be
                purpose = self._purpose_of(conn, ctx, None)
                if purpose is None:
                    raise model.invalid("purpose_not_set")
            self._registered_purpose(conn, ctx, purpose)
            pending = conn.execute(
                "SELECT COUNT(*) FROM access_requests r JOIN agents a USING (agent_id)"
                " WHERE agent_id = ? AND state = 'pending' AND r.declaration = a.declaration",
                (ctx.principal_id,),
            ).fetchone()[0]
            if pending >= model.MAX_PENDING_REQUESTS:
                raise Refusal("limit_exceeded", "too_many_pending_requests")
            access_request_id = model.new_id("acc")
            conn.execute(
                "INSERT INTO access_requests"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, NULL,"
                " (SELECT declaration FROM agents WHERE agent_id = ?2))",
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
