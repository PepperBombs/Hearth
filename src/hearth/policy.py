"""Grant evaluation. Everything not covered by a live grant is denied.

Reading and disclosing are approved separately, and every agent needs both: a ``read``
grant for itself and a ``disclose`` grant for the recipient the owner declared behind it,
for the same fields. Every further party needs a ``disclose`` grant of its own.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

Key = tuple[str, int]


@dataclass(frozen=True)
class Coverage:
    """Fields allowed for one memory version, and the grants that allow them."""

    fields: frozenset[str]
    grant_ids: tuple[str, ...]


def granted(
    conn: sqlite3.Connection,
    agent_id: str,
    action: str,
    purpose: str,
    recipient: str,
    now: str,
) -> dict[Key, Coverage]:
    """Live coverage per version for exactly this binding."""
    rows = conn.execute(
        "SELECT g.grant_id, g.memory_id, g.version, g.fields FROM grants g"
        " JOIN memories m ON m.memory_id = g.memory_id AND m.scope = g.scope"
        " JOIN memory_versions v ON v.memory_id = g.memory_id AND v.version = g.version"
        " JOIN agents a ON a.agent_id = g.agent_id AND a.status = 'active'"
        " JOIN purposes p ON p.purpose = g.purpose"
        " WHERE g.state = 'active' AND g.approved_at IS NOT NULL"
        " AND g.declaration = a.declaration"
        " AND g.agent_id = ? AND g.action = ? AND g.purpose = ?"
        " AND g.recipient = ? AND g.not_before <= ? AND g.expires_at > ?"
        " ORDER BY g.grant_id",
        (agent_id, action, purpose, recipient, now, now),
    )
    result: dict[Key, Coverage] = {}
    for row in rows:
        key = (row["memory_id"], row["version"])
        known = result.get(key, Coverage(frozenset(), ()))
        result[key] = Coverage(
            known.fields | frozenset(json.loads(row["fields"])),
            (*known.grant_ids, row["grant_id"]),
        )
    return result


def intersect(left: dict[Key, Coverage], right: dict[Key, Coverage]) -> dict[Key, Coverage]:
    result = {}
    for key in left.keys() & right.keys():
        shared = left[key].fields & right[key].fields
        if shared:
            result[key] = Coverage(shared, left[key].grant_ids + right[key].grant_ids)
    return result


def provider_chain(conn: sqlite3.Connection, agent_id: str) -> list[str] | None:
    """The recipient behind an agent, or None when the owner has declared none.

    ``none`` and ``unknown`` are never registered providers, so they end here too.
    """
    row = conn.execute(
        "SELECT model_provider FROM agents WHERE agent_id = ? AND status = 'active'", (agent_id,)
    ).fetchone()
    if row is None:
        return None
    provider = row["model_provider"]
    known = conn.execute("SELECT 1 FROM providers WHERE recipient = ?", (provider,)).fetchone()
    return [provider] if known else None


def recipient_chain(conn: sqlite3.Connection, recipient: str) -> list[str] | None:
    """The recipient itself plus everyone behind it, or None when unknown."""
    if recipient.startswith("agent:"):
        behind = provider_chain(conn, recipient[6:])
        return None if behind is None else [recipient, *behind]
    known = conn.execute("SELECT 1 FROM providers WHERE recipient = ?", (recipient,)).fetchone()
    return [recipient] if known else None


def readable(
    conn: sqlite3.Connection, agent_id: str, purpose: str, now: str
) -> tuple[dict[Key, Coverage], str]:
    """What the agent may receive now, with the audit reason if that is nothing."""
    chain = provider_chain(conn, agent_id)
    if chain is None:
        return {}, "recipient_not_declared"
    allowed = granted(conn, agent_id, "read", purpose, f"agent:{agent_id}", now)
    if not allowed:
        return {}, _earlier(conn, agent_id) or "no_read_grant"
    for provider in chain:
        allowed = intersect(allowed, granted(conn, agent_id, "disclose", purpose, provider, now))
    return allowed, _earlier(conn, agent_id) or "provider_not_approved"


def _earlier(conn: sqlite3.Connection, agent_id: str) -> str | None:
    """The reason, if the agent has grants that a later declaration ended."""
    found = conn.execute(
        "SELECT 1 FROM grants g JOIN agents a ON a.agent_id = g.agent_id"
        " WHERE g.agent_id = ? AND g.state = 'active' AND g.declaration != a.declaration",
        (agent_id,),
    ).fetchone()
    return "approved_for_earlier_recipient" if found else None


def disclosable(
    conn: sqlite3.Connection, agent_id: str, purpose: str, recipient: str, now: str
) -> tuple[dict[Key, Coverage], str]:
    """What the agent may pass to ``recipient``. Needs both permissions."""
    allowed, reason = readable(conn, agent_id, purpose, now)
    if not allowed:
        return {}, reason
    chain = recipient_chain(conn, recipient)
    if chain is None:
        return {}, "recipient_chain_unknown"
    for party in chain:
        allowed = intersect(allowed, granted(conn, agent_id, "disclose", purpose, party, now))
    return allowed, "no_disclose_grant"


def explain_missing(
    conn: sqlite3.Connection,
    agent_id: str,
    memory_id: str,
    version: int,
    purpose: str,
    now: str,
    fallback: str,
) -> str:
    """Audit-only reason for a refused version. Never shown to the agent."""
    if not conn.execute("SELECT 1 FROM memories WHERE memory_id = ?", (memory_id,)).fetchone():
        deleted = conn.execute(
            "SELECT 1 FROM tombstones WHERE kind = 'memory' AND value = ?", (memory_id,)
        ).fetchone()
        return "object_deleted" if deleted else "object_missing"
    if fallback == "recipient_not_declared":
        return fallback
    grants = conn.execute(
        "SELECT * FROM grants WHERE agent_id = ? AND memory_id = ? AND action = 'read'",
        (agent_id, memory_id),
    ).fetchall()
    if not grants:
        return "no_read_grant"
    grants = [row for row in grants if row["version"] == version]
    if not grants:
        return "version_not_granted"
    grants = [row for row in grants if row["purpose"] == purpose]
    if not grants:
        return "purpose_mismatch"
    live = [row for row in grants if row["state"] == "active"]
    if not live:
        revoked = any(row["state"] == "revoked" for row in grants)
        return "grant_revoked" if revoked else "grant_inactive"
    if all(row["expires_at"] <= now for row in live):
        return "grant_expired"
    if fallback != "approved_for_earlier_recipient":
        return fallback
    # Another version of an earlier recipient says nothing about this one.
    about_this = conn.execute(
        "SELECT 1 FROM grants g JOIN agents a ON a.agent_id = g.agent_id"
        " WHERE g.agent_id = ? AND g.memory_id = ? AND g.version = ? AND g.purpose = ?"
        " AND g.state = 'active' AND g.declaration != a.declaration",
        (agent_id, memory_id, version, purpose),
    ).fetchone()
    return fallback if about_this else "provider_not_approved"
