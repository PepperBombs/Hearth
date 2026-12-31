from __future__ import annotations

import copy
import hashlib
import json

import pytest

from hearth.contracts import MarkdownRecord, PortableSnapshot, ScanIssue
from hearth.owner_service import OwnerService, initialize
from hearth.storage import Database
from tests.conftest import PURPOSE, SCOPE, World, error_code


def record(uri: str, body: str, **changes) -> MarkdownRecord:
    values = {
        "source_uri": uri,
        "content_hash": hashlib.sha256(body.encode()).hexdigest(),
        "title": uri,
        "body": body,
        "front_matter": {},
        "modified_at": "2027-01-01T00:00:00+00:00",
        **changes,
    }
    return MarkdownRecord(**values)


@pytest.fixture
def notes(world: World):
    world.owner.authorize_source_root(root_label="notes", path="/synthetic", scope=SCOPE)
    return lambda *items: world.owner.import_markdown(root_label="notes", records=items)


def empty_owner(world: World, name: str = "other") -> OwnerService:
    database = Database(world.path.parent / f"{name}.db")
    return OwnerService(database, initialize(database, clock=world.clock), clock=world.clock)


def test_scan_requires_an_authorized_root(world):
    item = record("a.md", "x")
    assert error_code(world.owner.import_markdown, root_label="nope", records=[item]) == "forbidden"
    world.owner.authorize_source_root(root_label="notes", path="/synthetic", scope=SCOPE)
    assert (
        error_code(
            world.owner.authorize_source_root, root_label="notes", path="/elsewhere", scope=SCOPE
        )
        == "conflict"
    )
    world.owner.revoke_source_root("notes")
    assert error_code(world.owner.source_root_path, "notes") == "forbidden"
    assert (
        error_code(world.owner.import_markdown, root_label="notes", records=[item]) == "forbidden"
    )


def test_scan_diffs_and_never_trusts_front_matter(world, notes):
    claims = {"assertion_status": "user_confirmed", "grant": world.b_id}
    report = notes(record("a.md", "First", front_matter=claims), record("b.md", "Second"))
    assert (report.created, report.updated, report.unchanged) == (2, 0, 0)
    assert notes(record("a.md", "First"), record("b.md", "Second")).unchanged == 2
    report = notes(record("a.md", "First again"), ScanIssue("b.md", "unreadable", "x"))
    assert (report.updated, report.missing, len(report.issues)) == (1, 0, 1)
    assert notes(record("a.md", "First again")).missing == 1
    found = world.owner.search_memories("First again")[0]
    assert (found["version"], found["assertion_status"]) == (2, "unverified_import")
    assert found["evidence"] == "notes/a.md"
    assert world.owner.list_grants() == []


def test_scan_rejects_bad_records_and_is_atomic(world, notes):
    report = notes(
        record("../escape.md", "x"),
        record("/abs.md", "x"),
        record("bad.md", "x", content_hash="nope"),
        record("nan.md", "x", front_matter={"n": float("nan")}),
        record("good.md", "ok"),
    )
    assert report.created == 1 and len(report.issues) == 4
    before = len(world.owner.search_memories())
    twice = (record("new.md", "1"), record("new.md", "2"))
    assert error_code(notes, *twice) == "invalid_request"
    assert len(world.owner.search_memories()) == before


def test_deleted_source_does_not_return(world, notes):
    notes(record("a.md", "old"))
    notes(record("a.md", "new"))
    world.owner.delete_memory(world.owner.search_memories("new")[0]["memory_id"])
    again = notes(record("a.md", "new"), record("a.md.bak.md", "old"), record("moved.md", "new"))
    assert (again.created, again.blocked_by_deletion) == (0, 3)
    assert notes(record("a.md", "Something else altogether")).blocked_by_deletion == 1


def test_deleting_one_copy_keeps_the_other_portable(world, notes):
    notes(record("a.md", "Same text"), record("b.md", "Same text"))
    world.owner.delete_memory(world.owner.search_memories("a.md")[0]["memory_id"])
    report = empty_owner(world).import_snapshot(world.owner.export_snapshot())
    assert report.blocked_by_deletion == 0
    assert report.created == 3


def test_snapshot_round_trip_restores_data_but_no_authority(world, notes):
    notes(record("a.md", "First", front_matter={"tags": ["x", 1]}))
    world.owner.set_assertion(world.d, 1, "user_confirmed")
    world.claim(world.d, body="v2")
    world.grant()
    world.owner.revoke_grant(world.grant())
    world.owner.set_requesting(world.b_id, True)
    world.b.request_access(memory_id=world.p, version=1, fields=["body"], purpose=PURPOSE)
    snapshot = world.owner.export_snapshot()
    text = json.dumps(snapshot.tables)
    for forbidden in ("token", "credential", "/synthetic"):
        assert forbidden not in text
    for (digest,) in world.sql("SELECT token_hash FROM credentials"):
        assert digest not in text

    target = empty_owner(world)
    report = target.import_snapshot(snapshot)
    assert (report.created, report.inactive_grants) == (3, 4)  # reading and disclosing, twice
    back = target.export_snapshot().tables
    ignored = {"asserted_status", "state"}
    for table, rows in snapshot.tables.items():
        for old, new in zip(rows, back[table], strict=True):
            assert {k: v for k, v in old.items() if k not in ignored} == {
                k: v for k, v in new.items() if k not in ignored
            }
    assert {row["state"] for row in target.list_grants()} == {"imported_inactive"}
    assert {row["approved_at"] for row in target.list_grants()} == {None}
    assert {row["status"] for row in target.list_agents()} == {"disabled"}
    may = [(row["propose_scopes"], row["may_request_access"]) for row in target.list_agents()]
    assert may == [([], False)] * 2  # both had one of these permissions
    assert {row["asserted_status"] for row in back["memory_versions"]} == {
        "unverified_import",
        "agent_claim",
    }
    again = target.import_snapshot(snapshot)
    assert (again.created, again.unchanged, again.inactive_grants) == (0, 3, 0)


def test_reimport_changes_no_live_authority(world):
    grant = world.grant()
    snapshot = world.owner.export_snapshot()
    world.owner.revoke_grant(grant)
    world.owner.import_snapshot(snapshot)
    states = {row["grant_id"]: row["state"] for row in world.owner.list_grants()}
    assert states.pop(grant) == "revoked" and list(states.values()) == ["active"]
    assert error_code(world.read) == "not_found"


def test_tombstones_win_over_imported_rows(world):
    old = world.owner.export_snapshot()
    world.owner.delete_memory(world.d)
    report = world.owner.import_snapshot(old)
    assert (report.blocked_by_deletion, report.unchanged) == (1, 1)
    assert error_code(world.owner.get_memory, world.d) == "not_found"

    tables = copy.deepcopy(old.tables)
    tables["tombstones"] = world.owner.export_snapshot().tables["tombstones"]
    target = empty_owner(world)
    both = target.import_snapshot(PortableSnapshot(1, old.exported_at, tables))
    assert both.blocked_by_deletion == 1
    assert error_code(target.get_memory, world.d) == "not_found"


def _row(table, **changes):
    return lambda tables: tables[table][0].update(changes)


@pytest.mark.parametrize(
    "damage",
    [
        lambda t: t.pop("grants"),
        lambda t: t.update(credentials=[]),
        _row("agents", token_hash="0" * 64),
        _row("memories", current_version=7),
        _row("memories", scope="Bad Scope"),
        _row("memory_versions", version=True),
        _row("memory_versions", asserted_status="trusted"),
        _row("memory_versions", body=7),
        _row("memory_versions", superseded_by=1),
        _row("memory_versions", memory_id="mem_" + "1" * 32),
        _row("grants", fields='["everything"]'),
        _row("grants", agent_id="agt_" + "1" * 32),
        lambda t: t["memories"].append(dict(t["memories"][0])),
    ],
)
def test_malformed_snapshot_changes_nothing(world, damage):
    world.grant()
    snapshot = world.owner.export_snapshot()
    tables = copy.deepcopy(snapshot.tables)
    damage(tables)
    target = empty_owner(world)
    before = target.export_snapshot().tables
    bad = PortableSnapshot(1, snapshot.exported_at, tables)
    assert error_code(target.import_snapshot, bad) == "invalid_request"
    assert target.export_snapshot().tables == before


def test_unknown_version_and_conflicts_are_refused(world):
    snapshot = world.owner.export_snapshot()
    future = PortableSnapshot(2, snapshot.exported_at, snapshot.tables)
    assert error_code(world.owner.import_snapshot, future) == "invalid_request"
    tables = copy.deepcopy(snapshot.tables)
    tables["memory_versions"][0]["body"] = "altered"
    altered = PortableSnapshot(1, snapshot.exported_at, tables)
    assert error_code(world.owner.import_snapshot, altered) == "conflict"
