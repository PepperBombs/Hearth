"""What agents ask the owner to remember, and the owner's decision about it.

A proposal is not a memory. It becomes one only when the owner decides, in the same
transaction, and only once. Conflicts are looked for when the owner looks, so nothing about
them can reach the agent.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from . import model, policy, search
from .audit import AuditContext
from .core import Content, insert_memory, insert_version, validated_content
from .errors import Refusal

CONTENT = ("kind", "title", "body", "evidence", "occurred_at")
Row = dict[str, Any]


# -- the agent's side ------------------------------------------------------------------


def may_propose(conn: sqlite3.Connection, agent_id: str, scope: str | None = None) -> bool:
    """In this scope, or in any at all."""
    rows = conn.execute("SELECT scope FROM agent_propose_scopes WHERE agent_id = ?", (agent_id,))
    scopes = [row["scope"] for row in rows]
    return bool(scopes) if scope is None else scope in scopes


def record(
    conn: sqlite3.Connection,
    ctx: AuditContext,
    *,
    scope: str,
    target: tuple[str, int] | None,
    content: Content,
) -> None:
    """Keep one more for the owner. Depends on the agent's own proposals only."""
    memory_id, version = target or (None, None)
    values = (ctx.principal_id, scope, memory_id, version, *content.values())
    same = conn.execute(
        "SELECT proposal_id FROM proposals WHERE state = 'pending' AND agent_id = ? AND scope = ?"
        " AND target_memory_id IS ? AND base_version IS ? AND kind = ? AND title = ?"
        " AND body = ? AND evidence IS ? AND occurred_at IS ?",
        values,
    ).fetchone()
    if same is not None:
        ctx.proposal_id = same["proposal_id"]
        ctx.record(conn, "allowed", "already_waiting")
        return
    waiting = conn.execute(
        "SELECT COUNT(*) FROM proposals WHERE agent_id = ? AND state = 'pending'",
        (ctx.principal_id,),
    ).fetchone()[0]
    if waiting >= model.MAX_PENDING_PROPOSALS:
        raise Refusal("too_many_proposals", "too_many_proposals")
    ctx.proposal_id = model.new_id("prp")
    conn.execute(
        "INSERT INTO proposals VALUES"
        " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, NULL)",
        (ctx.proposal_id, *values, ctx.occurred_at),
    )
    ctx.record(conn, "allowed", "waits_for_owner")


# -- the owner's side ------------------------------------------------------------------


def _titles(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT m.memory_id, m.scope, m.current_version, v.title, v.asserted_status"
        " FROM memories m JOIN memory_versions v"
        " ON v.memory_id = m.memory_id AND v.version = m.current_version ORDER BY m.memory_id"
    ).fetchall()


def _conflicts(
    row: sqlite3.Row, memories: list[sqlite3.Row], waiting: list[sqlite3.Row]
) -> list[Row]:
    """Everything the owner should know before deciding. None of it is resolved here."""
    title = search.normalize(row["title"])
    target = row["target_memory_id"]
    found: list[Row] = []
    for memory in memories:
        if memory["memory_id"] == target:
            if memory["current_version"] != row["base_version"]:
                found.append(
                    {
                        "type": "newer_version",
                        "memory_id": target,
                        "version": memory["current_version"],
                        "title": memory["title"],
                        "status": memory["asserted_status"],
                    }
                )
        elif memory["scope"] == row["scope"] and search.normalize(memory["title"]) == title:
            found.append(
                {
                    "type": "same_title",
                    "memory_id": memory["memory_id"],
                    "version": memory["current_version"],
                    "title": memory["title"],
                    "status": memory["asserted_status"],
                }
            )
    for other in waiting:
        if other["proposal_id"] == row["proposal_id"]:
            continue
        same_memory = target is not None and other["target_memory_id"] == target
        same_title = other["scope"] == row["scope"] and search.normalize(other["title"]) == title
        if same_memory or same_title:
            found.append(
                {
                    "type": "other_proposal",
                    "proposal_id": other["proposal_id"],
                    "agent_id": other["agent_id"],
                    "title": other["title"],
                }
            )
    return found


def _waiting(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM proposals WHERE state = 'pending' ORDER BY created_at, proposal_id"
    ).fetchall()


def listed(conn: sqlite3.Connection) -> list[Row]:
    """All of them without their text, each with the types of its conflicts."""
    rows = conn.execute(
        "SELECT p.*, a.name AS agent_name FROM proposals p JOIN agents a USING (agent_id)"
        " ORDER BY p.created_at, p.proposal_id"
    ).fetchall()
    memories, waiting = _titles(conn), _waiting(conn)
    result = []
    for row in rows:
        conflicts = _conflicts(row, memories, waiting) if row["state"] == "pending" else []
        shown = {name: row[name] for name in row.keys() if name not in ("body", "evidence")}  # noqa: SIM118
        result.append({**shown, "conflicts": sorted({item["type"] for item in conflicts})})
    return result


def find(conn: sqlite3.Connection, ctx: AuditContext, proposal_id: str) -> sqlite3.Row:
    model.require(model.is_id(proposal_id, "prp"))
    row: sqlite3.Row | None = conn.execute(
        "SELECT p.*, a.name AS agent_name FROM proposals p JOIN agents a USING (agent_id)"
        " WHERE proposal_id = ?",
        (proposal_id,),
    ).fetchone()
    if row is None:
        raise Refusal("not_found", "proposal_missing")
    ctx.proposal_id = proposal_id
    return row


def review(conn: sqlite3.Connection, row: sqlite3.Row, now: str) -> Row:
    """One proposal with all the owner has to see, and a digest over exactly that."""
    shown: Row = dict(row)
    pending = row["state"] == "pending"
    conflicts = _conflicts(row, _titles(conn), _waiting(conn)) if pending else []
    current = None
    if row["target_memory_id"] is not None:
        found = conn.execute(
            "SELECT v.* FROM memories m JOIN memory_versions v ON v.memory_id = m.memory_id"
            " AND v.version = m.current_version WHERE m.memory_id = ?",
            (row["target_memory_id"],),
        ).fetchone()
        if found is not None:
            current = {name: found[name] for name in ("memory_id", "version", *CONTENT)}
            current["status"] = found["asserted_status"]
    about = [item["memory_id"] for item in conflicts if item["type"] == "same_title"]
    if pending and row["target_memory_id"] is not None:
        about.insert(0, row["target_memory_id"])
    shown |= {
        "conflicts": conflicts,
        "current": current,
        # Approving an update leaves these on the version they were given for.
        "older_grants": [grant for item in about for grant in _live_grants(conn, item, now)],
    }
    digest = hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()
    return {**shown, "digest": digest}


_OF_A_GRANT = (
    "grant_id", "memory_id", "version", "agent_id", "agent_name", "action", "recipient",
    "purpose", "expires_at",
)  # fmt: skip


def _live_grants(conn: sqlite3.Connection, memory_id: str, now: str) -> list[Row]:
    """Those nobody withdrew, and whether each still gives access: an upgrade or another
    recipient may have ended it."""
    rows = conn.execute(
        "SELECT g.*, a.name AS agent_name FROM grants g JOIN agents a USING (agent_id)"
        " WHERE g.memory_id = ? AND g.state = 'active' AND g.expires_at > ?"
        " ORDER BY g.created_at, g.grant_id",
        (memory_id, now),
    ).fetchall()
    worth = policy.GrantWorth(conn, now)
    return [
        {name: row[name] for name in _OF_A_GRANT} | {"gives_access": worth(row)["gives_access"]}
        for row in rows
    ]


def corrected(row: sqlite3.Row, correction: Mapping[str, Any] | None) -> Content:
    """The text to save. What the owner does not mention stays as proposed."""
    merged = {name: row[name] for name in CONTENT} | dict(correction or {})
    return validated_content(**merged)


def approve(
    conn: sqlite3.Connection,
    ctx: AuditContext,
    proposal_id: str,
    *,
    digest: str,
    correction: Mapping[str, Any] | None,
    replaces_memory_id: str | None,
    revoke_older_grants: bool,
) -> tuple[str, int, list[Row]]:
    """Write the memory and close the proposal. Returns it with the grants to stop."""
    row = find(conn, ctx, proposal_id)
    if row["state"] != "pending":
        raise Refusal("already_decided", "already_decided")
    shown = review(conn, row, ctx.occurred_at)
    if shown["digest"] != digest:
        raise Refusal("conflict", "changed_since_review")
    memory_id = row["target_memory_id"]
    if replaces_memory_id is not None:
        # Only one the owner was shown, and never another than the agent named.
        offered = [i["memory_id"] for i in shown["conflicts"] if i["type"] == "same_title"]
        model.require(memory_id is None and replaces_memory_id in offered)
        memory_id = replaces_memory_id
    older = [grant for grant in shown["older_grants"] if grant["memory_id"] == memory_id]
    # Asked to stop grants that this decision leaves alone: the owner must hear that.
    model.require(bool(older) or not shown["older_grants"] or not revoke_older_grants)
    content = corrected(row, correction)
    changed = any(content[name] != row[name] for name in CONTENT)  # type: ignore[literal-required]
    if memory_id is None:
        memory_id, version = insert_memory(conn, row["scope"], ctx.occurred_at), 1
    else:
        version = (
            1
            + conn.execute(
                "SELECT current_version FROM memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()[0]
        )
    insert_version(
        conn,
        memory_id=memory_id,
        version=version,
        author=("owner", ctx.principal_id) if changed else ("agent", row["agent_id"]),
        status="user_confirmed",
        now=ctx.occurred_at,
        **content,
    )
    decide(conn, ctx, proposal_id, "corrected" if changed else "approved", (memory_id, version))
    ctx.memory_id, ctx.version = memory_id, version
    ctx.record(conn, "allowed", "corrected_by_owner" if changed else "approved_by_owner")
    return memory_id, version, older if revoke_older_grants else []


def decide(
    conn: sqlite3.Connection,
    ctx: AuditContext,
    proposal_id: str,
    state: str,
    result: tuple[str, int] | None = None,
) -> None:
    conn.execute(
        "UPDATE proposals SET state = ?, decided_at = ?, result_memory_id = ?, result_version = ?"
        " WHERE proposal_id = ?",
        (state, ctx.occurred_at, *(result or (None, None)), proposal_id),
    )


def origin(conn: sqlite3.Connection, memory_id: str, version: int) -> Row | None:
    """Which proposal a version came from. For the owner only."""
    row = conn.execute(
        "SELECT p.proposal_id, p.agent_id, a.name AS agent_name, p.state FROM proposals p"
        " JOIN agents a USING (agent_id) WHERE p.result_memory_id = ? AND p.result_version = ?",
        (memory_id, version),
    ).fetchone()
    if row is None:
        return None
    return {
        "proposal_id": row["proposal_id"],
        "agent_id": row["agent_id"],
        "agent_name": row["agent_name"],
        "corrected": row["state"] == "corrected",
    }
