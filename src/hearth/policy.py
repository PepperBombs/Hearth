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
BEFORE_UPGRADE = -1  # the declaration of everything approved before there were such numbers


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
    declaration: int | None = None,
) -> dict[Key, Coverage]:
    """Live coverage per version for exactly this binding, under the present declaration
    unless another one is named."""
    rows = conn.execute(
        "SELECT g.grant_id, g.memory_id, g.version, g.fields FROM grants g"
        " JOIN memories m ON m.memory_id = g.memory_id AND m.scope = g.scope"
        " JOIN memory_versions v ON v.memory_id = g.memory_id AND v.version = g.version"
        " JOIN agents a ON a.agent_id = g.agent_id AND a.status = 'active'"
        " JOIN purposes p ON p.purpose = g.purpose"
        " WHERE g.state = 'active' AND g.approved_at IS NOT NULL"
        " AND g.declaration = COALESCE(?, a.declaration)"
        " AND g.agent_id = ? AND g.action = ? AND g.purpose = ?"
        " AND g.recipient = ? AND g.not_before <= ? AND g.expires_at > ?"
        " ORDER BY g.grant_id",
        (declaration, agent_id, action, purpose, recipient, now, now),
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


def ended_by(grant: sqlite3.Row, agent: sqlite3.Row) -> str | None:
    """What ended a grant or request that the owner did not withdraw."""
    if grant["declaration"] == agent["declaration"]:
        return None
    return "upgrade" if grant["declaration"] == BEFORE_UPGRADE else "recipient_changed"


def ended_by_upgrade(
    conn: sqlite3.Connection,
    agent_id: str,
    key: Key,
    fields: tuple[str, ...],
    purpose: str,
    now: str,
) -> bool:
    """Whether the old approvals would still allow this, had the upgrade not ended them, and
    the agent may be told so.

    They are judged by the rule they were made under. An agent without a declared recipient
    needed no disclosure. What the owner approved since does not count for this, but its end
    does, and so does a change of recipient since, except naming the first one:
    ``told_of_upgrade`` is 1 more than the declaration up to which the old approvals count,
    and it is above 1 only if there was no recipient at the upgrade.
    """
    agent = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    if agent["told_of_upgrade"] != agent["declaration"] + 1:
        return False
    chain = provider_chain(conn, agent_id)
    had_recipient = chain is not None and agent["declaration"] == 0
    used = frozenset(fields)
    parties = [("read", f"agent:{agent_id}"), *(("disclose", one) for one in chain or ())]
    for action, party in parties:
        if action == "read" or had_recipient:
            old = granted(conn, agent_id, action, purpose, party, now, BEFORE_UPGRADE).get(key)
            if old is None or not used <= old.fields:
                return False
        if _ended_since(conn, (agent_id, *key, purpose, action, party), used, now):
            return False
    return True


def _ended_since(
    conn: sqlite3.Connection, binding: tuple[object, ...], used: frozenset[str], now: str
) -> bool:
    """Whether an approval from after the upgrade is over for one of these fields, and no
    other one covered the field at that moment. A later one does not undo it."""
    rows = conn.execute(
        "SELECT approved_at, fields, MIN(expires_at, COALESCE(revoked_at, expires_at)) AS ended"
        " FROM grants WHERE agent_id = ? AND memory_id = ? AND version = ? AND purpose = ?"
        " AND action = ? AND recipient = ? AND approved_at IS NOT NULL AND declaration != ?",
        (*binding, BEFORE_UPGRADE),
    ).fetchall()
    for row in rows:
        if row["ended"] > now:
            continue
        lost = used & frozenset(json.loads(row["fields"]))
        for other in rows:
            if other["approved_at"] <= row["ended"] < other["ended"]:
                lost -= frozenset(json.loads(other["fields"]))
        if lost:
            return True
    return False


_EARLIER = {
    "upgrade": "approval_ended_by_upgrade",
    "recipient_changed": "approved_for_earlier_recipient",
}


def _earlier(
    conn: sqlite3.Connection, agent_id: str, about: tuple[str, int, str] | None = None
) -> str | None:
    """The reason, if the agent has grants that were ended without a withdrawal: any, or
    those for one version and purpose."""
    agent = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    rows = conn.execute(
        "SELECT * FROM grants WHERE agent_id = ? AND state = 'active' ORDER BY declaration DESC",
        (agent_id,),
    ).fetchall()
    for row in rows:
        if about is None or (row["memory_id"], row["version"], row["purpose"]) == about:
            why = ended_by(row, agent)
            if why is not None:
                return _EARLIER[why]
    return None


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
    if fallback not in _EARLIER.values():
        return fallback
    # Another version of an earlier recipient says nothing about this one.
    return _earlier(conn, agent_id, (memory_id, version, purpose)) or "provider_not_approved"


class GrantWorth:
    """Whether a grant gives access now, and what the owner can do if it does not."""

    def __init__(self, conn: sqlite3.Connection, now: str) -> None:
        self._conn, self._now = conn, now
        self._live: dict[tuple[str, ...], dict[Key, Coverage]] = {}
        self._agents = {row["agent_id"]: row for row in conn.execute("SELECT * FROM agents")}

    def __call__(self, row: sqlite3.Row) -> dict[str, object]:
        needed = self._needed(row)
        return {
            "gives_access": needed == [],
            "still_needed": needed or [],
            "ended_by": ended_by(row, self._agents[row["agent_id"]])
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
        if provider_chain(self._conn, row["agent_id"]) is None:
            return ["declare_recipient", "approve_again"]
        if row["declaration"] != agent["declaration"]:
            return ["approve_again"]
        chain = recipient_chain(self._conn, row["recipient"])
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
            self._live[about] = granted(self._conn, *about, self._now)
        found = self._live[about].get((row["memory_id"], row["version"]))
        return found.fields if found else frozenset()
