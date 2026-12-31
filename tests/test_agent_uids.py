"""Each agent's credential counts only from the uid the owner registered for it.

These tests hand the peer uid to the services directly. Separate system users
are covered by ``test_isolation_real.py``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from hearth import storage
from hearth.agent_service import AgentService
from hearth.contracts import PortableSnapshot
from hearth.owner_service import OwnerService, initialize
from hearth.storage import Database
from tests.conftest import PURPOSE, World, error_code
from tests.harness import stored, table

A_UID, B_UID, C_UID = 3001, 3002, 3003


def session(world: World, token: str, uid: int | None) -> AgentService:
    return AgentService(
        Database(world.path), token, clock=world.clock, peer_uid=uid, separated=True
    )


def last(world: World) -> tuple[Any, ...]:
    row = table(world.path, "audit_events")[-1]
    return row["actor_id"], row["claimed_actor_id"], row["peer_uid"], row["reason"]


@pytest.fixture
def bound(world: World) -> World:
    world.owner.bind_agent(world.a_id, A_UID)
    world.owner.bind_agent(world.b_id, B_UID)
    return world


def test_only_the_registered_uid_is_accepted(bound: World):
    bound.grant()
    assert session(bound, bound.a_token, A_UID).check() == bound.a_id
    assert last(bound) == (bound.a_id, None, A_UID, "authenticated")
    assert bound.read(session(bound, bound.b_token, B_UID))["fields"]

    # A with B's credential: refused, and B is named only as claimed.
    for uid in (A_UID, C_UID, None):
        assert error_code(session(bound, bound.b_token, uid).check) == "unauthenticated"
        assert last(bound) == (None, bound.b_id, uid, "agent_uid_mismatch")
    # From outside, this looks like any other failed login.
    assert error_code(session(bound, "wrong", A_UID).check) == "unauthenticated"
    assert last(bound) == (None, None, A_UID, "credential_unknown")
    assert error_code(session(bound, bound.owner_token, A_UID).check) == "unauthenticated"
    owner_id = table(bound.path, "owners")[0]["owner_id"]
    assert last(bound) == (None, owner_id, A_UID, "owner_credential_on_wrong_channel")


def test_unregistered_agents_are_refused_until_the_owner_acts(world: World):
    agent = session(world, world.a_token, A_UID)
    assert error_code(agent.check) == "unauthenticated"
    assert last(world) == (None, world.a_id, A_UID, "agent_uid_not_registered")
    world.owner.bind_agent(world.a_id, A_UID)
    assert agent.check() == world.a_id
    # Single-user mode neither needs nor checks a registration.
    assert world.b.check() == world.b_id


def test_every_change_ends_open_sessions(bound: World):
    bound.grant()
    owner = bound.owner

    def replace() -> None:
        owner.bind_agent(bound.b_id, C_UID)

    def there_and_back() -> None:
        owner.bind_agent(bound.b_id, C_UID)
        owner.bind_agent(bound.b_id, B_UID)

    def same_again() -> None:
        owner.bind_agent(bound.b_id, B_UID)

    def remove() -> None:
        owner.unbind_agent(bound.b_id)

    for change, reason in (
        (replace, "agent_uid_mismatch"),
        (there_and_back, "agent_uid_registered_anew"),
        (same_again, "agent_uid_registered_anew"),
        (remove, "agent_uid_not_registered"),
    ):
        owner.bind_agent(bound.b_id, B_UID)
        live = session(bound, bound.b_token, B_UID)
        live.check()
        # Already authorised, but not delivered: the gate checks again.
        prepared = live.prepare_read(
            memory_id=bound.d, version=1, fields=["body"], purpose=PURPOSE
        )
        change()
        assert error_code(live.deliver, prepared) == "unauthenticated"
        assert last(bound) == (None, bound.b_id, B_UID, reason)
        assert error_code(live.list_memories, purpose=PURPOSE) == "unauthenticated"
    # Agent A never noticed.
    assert session(bound, bound.a_token, A_UID).check() == bound.a_id


def test_one_uid_per_agent_and_one_agent_per_uid(bound: World):
    owner = bound.owner
    assert error_code(owner.bind_agent, bound.a_id, B_UID) == "conflict"
    assert error_code(owner.register_agent, name="agent-c", uid=B_UID) == "conflict"
    assert {row["uid"] for row in owner.list_agents()} == {A_UID, B_UID}
    # The database refuses it as well, whatever the program does.
    insert = "INSERT INTO agent_uids VALUES (?, ?, ?, ?)"
    for values in (
        (bound.a_id, C_UID, "x", "t"),
        ("agt_none", B_UID, "x", "t"),
        ("agt_none", -1, "x", "t"),
        ("agt_none", "root", "x", "t"),
        (None, C_UID, "x", "t"),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            bound.sql(insert, *values)
    for wrong in (-1, 2**32 - 1, True, "3003", 3003.0):
        assert error_code(owner.bind_agent, bound.a_id, wrong) == "invalid_request"

    # A disabled or unregistered agent frees its uid.
    owner.disable_agent(bound.b_id)
    added = owner.register_agent(name="agent-c", uid=B_UID)
    assert session(bound, added["token"], B_UID).check() == added["agent_id"]
    assert error_code(owner.unbind_agent, bound.b_id) == "not_found"
    owner.unbind_agent(bound.a_id)
    assert error_code(owner.unbind_agent, bound.a_id) == "not_found"


def test_registrations_never_travel_with_a_bundle(bound: World, tmp_path: Path):
    snapshot = bound.owner.export_snapshot()
    assert isinstance(snapshot, PortableSnapshot)
    assert not any("uid" in name for name in snapshot.tables)
    assert not any("uid" in key for rows in snapshot.tables.values() for row in rows for key in row)
    target = Database(tmp_path / "new" / "hearth.db")
    owner = OwnerService(target, initialize(target, clock=bound.clock), clock=bound.clock)
    owner.import_snapshot(snapshot)
    assert table(target.path, "agent_uids") == []
    assert {row["uid"] for row in owner.list_agents()} == {None}


def test_migration_keeps_every_row_and_registers_nobody(world: World, tmp_path, monkeypatch):
    """A version 1 database, filled by copying the rows of a current one."""
    world.grant()
    old = tmp_path / "old" / "hearth.db"
    with monkeypatch.context() as patch:
        first = storage._migrations()[:1]
        patch.setattr(storage, "_migrations", lambda: first)
        Database(old).create()
    conn = sqlite3.connect(old)
    conn.execute("ATTACH ? AS new", (str(world.path),))
    tables = "SELECT name FROM main.sqlite_master WHERE type = 'table'"
    names = [row[0] for row in conn.execute(tables)]
    for name in names:
        if name == "sqlite_sequence":
            continue
        columns = ", ".join(row[1] for row in conn.execute(f"PRAGMA main.table_info({name})"))
        conn.execute(f"INSERT INTO main.{name} ({columns}) SELECT {columns} FROM new.{name}")
    conn.commit()
    assert conn.execute("PRAGMA main.user_version").fetchone() == (1,)
    conn.close()
    before, audit = stored(old), table(old, "audit_events")
    assert audit and before["grants"] and "agent_uids" not in before

    assert Database(old).migrate() == 2
    after = stored(old)
    for name in ("agent_uids", "agent_propose_scopes", "proposals"):
        assert after.pop(name) == []
    new = {"declaration": 0, "purpose": None, "may_request_access": 0, "told_of_upgrade": 0}
    before["agents"] = [{**row, **new} for row in before["agents"]]
    before["grants"] = [{**row, "declaration": -1} for row in before["grants"]]  # ended
    assert after == before
    added = {"peer_uid": None, "claimed_actor_id": None, "proposal_id": None}
    assert table(old, "audit_events") == [{**row, **added} for row in audit]
    moved = World(**{**vars(world), "path": old})
    assert error_code(session(moved, world.a_token, A_UID).check) == "unauthenticated"
    assert last(moved)[3] == "agent_uid_not_registered"
    assert moved.a.check() == world.a_id
