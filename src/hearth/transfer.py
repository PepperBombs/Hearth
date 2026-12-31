"""Core side of import and export: diffing, snapshot rows and their validation.

File formats belong to the adapters. Everything arriving here is untrusted.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, cast

from . import model
from .audit import AuditContext
from .contracts import SNAPSHOT_FORMAT_VERSION, MarkdownRecord, PortableSnapshot, ScanIssue
from .core import insert_memory, insert_version
from .errors import Refusal

IMPORT_STATUS = "unverified_import"
MAX_FRONT_MATTER = 16_384
MAX_URI = 1_000
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass
class ScanReport:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    # Stored sources of this root that the scan did not contain. Never deleted.
    missing: int = 0
    # Files that match an owner deletion and were therefore not imported.
    blocked_by_deletion: int = 0
    issues: list[ScanIssue] = field(default_factory=list)


@dataclass
class SnapshotReport:
    created: int = 0
    unchanged: int = 0
    blocked_by_deletion: int = 0
    inactive_grants: int = 0


def source_key(root_label: str, source_uri: str) -> str:
    return hashlib.sha256(f"{root_label}\0{source_uri}".encode()).hexdigest()


def bury(conn: sqlite3.Connection, memory_id: str, now: str) -> None:
    """Delete a memory with its history and sources, leaving digests only."""
    marks = [("memory", memory_id)]
    source = conn.execute(
        "SELECT source_key FROM sources WHERE memory_id = ?", (memory_id,)
    ).fetchone()
    if source is not None:
        key = source["source_key"]
        marks.append(("source", key))
        marks.extend(
            ("content", row["content_hash"])
            for row in conn.execute(
                # A copy that is still stored elsewhere was not deleted.
                "SELECT DISTINCT content_hash FROM source_revisions WHERE source_key = ?"
                " AND content_hash NOT IN"
                " (SELECT content_hash FROM source_revisions WHERE source_key != ?)",
                (key, key),
            )
        )
        conn.execute("DELETE FROM source_revisions WHERE source_key = ?", (key,))
        conn.execute("DELETE FROM sources WHERE source_key = ?", (key,))
    conn.executemany(
        "INSERT OR IGNORE INTO tombstones VALUES (?, ?, ?)", [(*mark, now) for mark in marks]
    )
    # Their text is about this memory, so it goes as well.
    conn.execute(
        "DELETE FROM proposals WHERE ? IN (target_memory_id, result_memory_id)", (memory_id,)
    )
    conn.execute("DELETE FROM memory_versions WHERE memory_id = ?", (memory_id,))
    conn.execute("DELETE FROM memories WHERE memory_id = ?", (memory_id,))


def _buried(conn: sqlite3.Connection, kind: str, value: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM tombstones WHERE kind = ? AND value = ?", (kind, value)
        ).fetchone()
        is not None
    )


def _safe_uri(uri: object) -> bool:
    if not isinstance(uri, str) or not 0 < len(uri) <= MAX_URI or "\\" in uri:
        return False
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in uri):
        return False
    path = PurePosixPath(uri)
    return not path.is_absolute() and ".." not in path.parts and str(path) == uri and uri != "."


def _front_matter_text(value: object) -> str:
    model.require(isinstance(value, dict))
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        encoded.encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise model.invalid() from None
    model.require(len(encoded) <= MAX_FRONT_MATTER)
    return encoded


def _record_problem(item: MarkdownRecord) -> str:
    """Name the common causes, so the owner can fix the file."""
    if isinstance(item.body, str) and not item.body.strip():
        return "empty_body"
    if isinstance(item.body, str) and len(item.body) > model.MAX_BODY:
        return "body_too_long"
    if isinstance(item.title, str) and len(item.title) > model.MAX_TITLE:
        return "title_too_long"
    return "invalid_record"


def apply_scan(
    conn: sqlite3.Connection,
    ctx: AuditContext,
    *,
    root_label: str,
    scope: str,
    kind: str,
    items: list[MarkdownRecord | ScanIssue],
) -> ScanReport:
    report = ScanReport()
    seen: set[str] = set()
    for item in items:
        if isinstance(item, ScanIssue):
            report.issues.append(item)
            if _safe_uri(item.source_uri):
                seen.add(source_key(root_label, item.source_uri))  # unreadable, not missing
            continue
        if not _safe_uri(item.source_uri):
            report.issues.append(ScanIssue("", "unsafe_source_uri", "Record was not imported."))
            continue
        key = source_key(root_label, item.source_uri)
        if key in seen:
            raise Refusal("invalid_request", "duplicate_source_uri")
        seen.add(key)
        try:
            title = model.text(item.title, model.MAX_TITLE)
            body = model.text(item.body, model.MAX_BODY)
            model.require(
                isinstance(item.content_hash, str) and bool(_SHA256.fullmatch(item.content_hash))
            )
            modified_at = model.timestamp(item.modified_at)
            front_matter = _front_matter_text(item.front_matter)
        except Refusal:
            report.issues.append(
                ScanIssue(item.source_uri, _record_problem(item), "Record was not imported.")
            )
            continue
        _apply_record(
            conn,
            ctx,
            report,
            key=key,
            root_label=root_label,
            scope=scope,
            kind=kind,
            uri=item.source_uri,
            content_hash=item.content_hash,
            title=title,
            body=body,
            modified_at=modified_at,
            front_matter=front_matter,
        )
    stored = conn.execute("SELECT source_key FROM sources WHERE root_label = ?", (root_label,))
    report.missing = sum(row["source_key"] not in seen for row in stored)
    return report


def _apply_record(
    conn: sqlite3.Connection,
    ctx: AuditContext,
    report: ScanReport,
    *,
    key: str,
    root_label: str,
    scope: str,
    kind: str,
    uri: str,
    content_hash: str,
    title: str,
    body: str,
    modified_at: str,
    front_matter: str,
) -> None:
    latest = conn.execute(
        "SELECT s.memory_id, r.content_hash, m.current_version, m.scope FROM sources s"
        " JOIN source_revisions r ON r.source_key = s.source_key"
        " JOIN memories m ON m.memory_id = s.memory_id"
        " WHERE s.source_key = ? ORDER BY r.version DESC LIMIT 1",
        (key,),
    ).fetchone()
    if latest is not None and latest["scope"] != scope:
        raise Refusal("conflict", "source_scope_changed")
    if latest is not None and latest["content_hash"] == content_hash:
        report.unchanged += 1
        return
    if _buried(conn, "source", key) or _buried(conn, "content", content_hash):
        report.blocked_by_deletion += 1
        return
    if latest is None:
        memory_id, version = insert_memory(conn, scope, ctx.occurred_at), 1
        conn.execute("INSERT INTO sources VALUES (?, ?, ?, ?)", (key, root_label, uri, memory_id))
        report.created += 1
    else:
        memory_id, version = latest["memory_id"], latest["current_version"] + 1
        report.updated += 1
    insert_version(
        conn,
        memory_id=memory_id,
        version=version,
        kind=kind,
        title=title,
        body=body,
        evidence=f"{root_label}/{uri}",
        occurred_at=None,
        author=("import", root_label),
        status=IMPORT_STATUS,
        now=ctx.occurred_at,
    )
    conn.execute(
        "INSERT INTO source_revisions VALUES (?, ?, ?, ?, ?)",
        (key, version, content_hash, front_matter, modified_at),
    )
    ctx.record(conn, "allowed", IMPORT_STATUS, memory_id=memory_id, version=version)


# -- portable snapshots ----------------------------------------------------------

Check = Callable[[object], bool]
Row = dict[str, Any]


def _checked(check: Callable[..., object], *args: object, **kwargs: object) -> Check:
    def run(value: object) -> bool:
        try:
            check(value, *args, **kwargs)
        except Refusal:
            return False
        return True

    return run


def _identifier(prefix: str) -> Check:
    return lambda value: model.is_id(value, prefix)


def _one_of(*options: str) -> Check:
    return lambda value: isinstance(value, str) and value in options


def _optional(check: Check) -> Check:
    return lambda value: value is None or check(value)


def _digest(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA256.fullmatch(value))


def _grant_fields(value: object) -> bool:
    try:
        names = json.loads(value) if isinstance(value, str) else None
        return isinstance(names, list) and list(model.fields(names)) == names
    except (ValueError, RecursionError, Refusal):
        return False


def _front_matter(value: object) -> bool:
    try:
        return isinstance(value, str) and _front_matter_text(json.loads(value)) == value
    except (ValueError, RecursionError, Refusal):
        return False


_time = _checked(model.timestamp)
_version = _checked(model.positive)

# The only tables and columns that can leave or enter, per format version.
# Credentials, owners, write and propose scopes, purposes, providers, source roots,
# access requests, proposals and audit rows are local and never exported.
_FORMAT_1: dict[str, dict[str, Check]] = {
    "agents": {
        "agent_id": _identifier("agt"),
        "name": _checked(model.text, 100),
        "created_at": _time,
    },
    "memories": {
        "memory_id": _identifier("mem"),
        "scope": _checked(model.scope),
        "current_version": _version,
        "created_at": _time,
    },
    "memory_versions": {
        "memory_id": _identifier("mem"),
        "version": _version,
        "kind": _one_of(*model.KINDS),
        "title": _checked(model.text, model.MAX_TITLE),
        "body": _checked(model.text, model.MAX_BODY),
        "evidence": _checked(model.optional_text, model.MAX_EVIDENCE),
        "occurred_at": _checked(model.optional_timestamp),
        "author_kind": _one_of("owner", "agent", "import"),
        "author_id": _checked(model.text, 100),
        "asserted_status": _one_of(
            "agent_claim", "inference", "user_confirmed", "disputed", IMPORT_STATUS
        ),
        "superseded_by": _optional(_version),
        "created_at": _time,
    },
    "sources": {
        "source_key": _digest,
        "root_label": _checked(model.scope),
        "source_uri": _safe_uri,
        "memory_id": _identifier("mem"),
    },
    "source_revisions": {
        "source_key": _digest,
        "version": _version,
        "content_hash": _digest,
        "front_matter": _front_matter,
        "modified_at": _time,
    },
    "grants": {
        "grant_id": _identifier("grt"),
        "agent_id": _identifier("agt"),
        "memory_id": _identifier("mem"),
        "version": _version,
        "scope": _checked(model.scope),
        "fields": _grant_fields,
        "purpose": _checked(model.purpose),
        "action": _one_of(*model.ACTIONS),
        "recipient": model.is_recipient,
        "not_before": _time,
        "expires_at": _time,
        "state": _one_of("active", "revoked", "imported_inactive"),
        "created_at": _time,
        "revoked_at": _optional(_time),
    },
    "tombstones": {
        "kind": _one_of("memory", "source", "content"),
        "value": lambda value: model.is_id(value, "mem") or _digest(value),
        "deleted_at": _time,
    },
}

SNAPSHOT_SCHEMAS = {1: _FORMAT_1}


def build_snapshot(conn: sqlite3.Connection, now: str) -> PortableSnapshot:
    tables: dict[str, list[dict[str, object]]] = {}
    for table, schema in SNAPSHOT_SCHEMAS[SNAPSHOT_FORMAT_VERSION].items():
        columns = ", ".join(schema)
        order = ", ".join(list(schema)[:2])
        rows = conn.execute(f"SELECT {columns} FROM {table} ORDER BY {order}")
        tables[table] = [dict(row) for row in rows]
    return PortableSnapshot(SNAPSHOT_FORMAT_VERSION, now, tables)


def _validate(snapshot: PortableSnapshot) -> dict[str, list[Row]]:
    """Check shape, values and references before anything is written."""
    model.require(type(snapshot.format_version) is int)
    schemas = SNAPSHOT_SCHEMAS.get(snapshot.format_version)
    if schemas is None:
        raise Refusal("invalid_request", "snapshot_version_unsupported")
    model.timestamp(snapshot.exported_at)
    # Rows are opaque to the contract; the checks below establish their types.
    tables = cast(dict[str, list[Row]], snapshot.tables)
    model.require(isinstance(tables, dict) and tables.keys() == schemas.keys())
    for name, schema in schemas.items():
        model.require(isinstance(tables[name], list))
        for row in tables[name]:
            model.require(isinstance(row, dict) and row.keys() == schema.keys())
            model.require(all(check(row[column]) for column, check in schema.items()))

    def unique(table: str, *columns: str) -> set[tuple[object, ...]]:
        keys = [tuple(row[column] for column in columns) for row in tables[table]]
        model.require(len(keys) == len(set(keys)))
        return set(keys)

    agents = unique("agents", "agent_id")
    unique("agents", "name")
    unique("memories", "memory_id")
    unique("memory_versions", "memory_id", "version")
    versions = {(row["memory_id"], row["version"]) for row in tables["memory_versions"]}
    unique("sources", "source_key")
    unique("sources", "memory_id")
    unique("source_revisions", "source_key", "version")
    unique("grants", "grant_id")
    unique("tombstones", "kind", "value")

    last: dict[str, int] = {row["memory_id"]: row["current_version"] for row in tables["memories"]}
    model.require(sum(last.values()) == len(versions))
    for memory_id, version in versions:
        model.require(memory_id in last and version <= last[memory_id])
    for row in tables["memory_versions"]:
        newer = row["superseded_by"]
        model.require(newer is None or row["version"] < newer <= last[row["memory_id"]])
    owners = {}
    for row in tables["sources"]:
        model.require(row["memory_id"] in last)
        model.require(row["source_key"] == source_key(row["root_label"], row["source_uri"]))
        owners[row["source_key"]] = row["memory_id"]
    for row in tables["source_revisions"]:
        model.require((owners.get(row["source_key"]), row["version"]) in versions)
    model.require({row["source_key"] for row in tables["source_revisions"]} == owners.keys())
    model.require(all((row["agent_id"],) in agents for row in tables["grants"]))
    return tables


def _insert(conn: sqlite3.Connection, table: str, row: Row) -> None:
    conn.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
        tuple(row.values()),
    )


def _same_history(conn: sqlite3.Connection, memory: Row, versions: list[Row]) -> bool:
    """True if the stored memory already contains exactly these versions.

    Confirmation state is local, so a differing status is not a conflict.
    """
    stored = conn.execute(
        "SELECT scope FROM memories WHERE memory_id = ?", (memory["memory_id"],)
    ).fetchone()
    if stored["scope"] != memory["scope"]:
        return False
    ignored = ("asserted_status", "superseded_by")
    for row in versions:
        found = conn.execute(
            "SELECT * FROM memory_versions WHERE memory_id = ? AND version = ?",
            (row["memory_id"], row["version"]),
        ).fetchone()
        if found is None or any(found[name] != row[name] for name in row if name not in ignored):
            return False
    return True


def apply_snapshot(conn: sqlite3.Connection, snapshot: PortableSnapshot) -> SnapshotReport:
    """Merge validated rows. Any conflict refuses the whole snapshot.

    No row can restore authority: agents arrive disabled without credentials,
    grants arrive inactive, no agent may write imported memories, and a
    confirmation has to be repeated by the owner of this database.
    """
    tables = _validate(snapshot)
    report = SnapshotReport()

    for mark in tables["tombstones"]:
        live = {
            "memory": "SELECT 1 FROM memories WHERE memory_id = ?",
            "source": "SELECT 1 FROM sources WHERE source_key = ?",
            "content": "SELECT 1 FROM source_revisions WHERE content_hash = ?",
        }[mark["kind"]]
        if conn.execute(live, (mark["value"],)).fetchone():
            raise Refusal("conflict", "snapshot_deletes_live_data")
        conn.execute(
            "INSERT OR IGNORE INTO tombstones VALUES (?, ?, ?)",
            (mark["kind"], mark["value"], mark["deleted_at"]),
        )

    for agent in tables["agents"]:
        if conn.execute("SELECT 1 FROM agents WHERE agent_id = ?", (agent["agent_id"],)).fetchone():
            continue
        if conn.execute("SELECT 1 FROM agents WHERE name = ?", (agent["name"],)).fetchone():
            raise Refusal("conflict", "agent_name_taken")
        _insert(conn, "agents", {**agent, "status": "disabled", "model_provider": "unknown"})

    versions: dict[str, list[Row]] = {}
    for row in tables["memory_versions"]:
        versions.setdefault(row["memory_id"], []).append(row)
    revisions: dict[str, list[Row]] = {}
    for row in tables["source_revisions"]:
        revisions.setdefault(row["source_key"], []).append(row)
    sources = {row["memory_id"]: row for row in tables["sources"]}

    for memory in tables["memories"]:
        memory_id = memory["memory_id"]
        source = sources.get(memory_id)
        history = revisions[source["source_key"]] if source else []
        if (
            _buried(conn, "memory", memory_id)
            or (source and _buried(conn, "source", source["source_key"]))
            or any(_buried(conn, "content", row["content_hash"]) for row in history)
        ):
            report.blocked_by_deletion += 1
            continue
        if conn.execute("SELECT 1 FROM memories WHERE memory_id = ?", (memory_id,)).fetchone():
            if not _same_history(conn, memory, versions[memory_id]):
                raise Refusal("conflict", "memory_differs")
            report.unchanged += 1
            continue
        _insert(conn, "memories", memory)
        for row in versions[memory_id]:
            confirmed = row["asserted_status"] == "user_confirmed"
            status = IMPORT_STATUS if confirmed else row["asserted_status"]
            _insert(conn, "memory_versions", {**row, "asserted_status": status})
        if source:
            if conn.execute(
                "SELECT 1 FROM sources WHERE source_key = ?", (source["source_key"],)
            ).fetchone():
                raise Refusal("conflict", "source_already_imported")
            _insert(conn, "sources", source)
            for row in history:
                _insert(conn, "source_revisions", row)
        report.created += 1

    for grant in tables["grants"]:
        if conn.execute("SELECT 1 FROM grants WHERE grant_id = ?", (grant["grant_id"],)).fetchone():
            continue
        # The state ends it, whatever the declaration, which a bundle does not carry.
        _insert(conn, "grants", {**grant, "state": "imported_inactive", "declaration": 0})
        report.inactive_grants += 1
    return report
