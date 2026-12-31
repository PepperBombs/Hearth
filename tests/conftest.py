from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from hearth.agent_service import AgentService
from hearth.errors import HearthError
from hearth.owner_service import OwnerService, initialize
from hearth.storage import Database
from tests.harness import CoreProcess
from tests.history import old_claim

PURPOSE = "project handover"
SCOPE = "project:hearth"
D_TITLE = "Storage plan"
D_BODY = "Project decision: use local storage"
P_BODY = "Private decision: synthetic secret content"
PROVIDER = "provider:lab"  # declared behind both agents


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2027, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@dataclass
class World:
    """Synthetic owner, agents A and B, an old decision D by A, owner-only record P.

    A may propose. Neither can write, and both can read only with two grants.
    """

    path: Path
    clock: Clock
    owner_token: str
    owner: OwnerService
    a_id: str
    a_token: str
    b_id: str
    b_token: str
    d: str
    p: str

    @property
    def a(self) -> AgentService:
        return AgentService(Database(self.path), self.a_token, clock=self.clock)

    @property
    def b(self) -> AgentService:
        return AgentService(Database(self.path), self.b_token, clock=self.clock)

    def claim(self, memory_id: str | None = None, **changes) -> str:
        """A claim that A wrote when agents could still write; or the next version of one."""
        content = {"scope": SCOPE, **decision(**changes)}
        return old_claim(
            self.path, self.a_id, memory_id=memory_id, now=self.clock.now, **content
        )

    def grant(self, memory_id: str | None = None, **changes) -> str:
        """Approve reading and disclosing, as an agent needs both. Returns the read grant."""
        read = self.grant_one(memory_id, **changes)
        self.grant_one(memory_id, **changes, action="disclose", recipient=PROVIDER)
        return read

    def grant_one(self, memory_id: str | None = None, **changes) -> str:
        values = {
            "agent_id": self.b_id,
            "memory_id": memory_id or self.d,
            "version": 1,
            "fields": ["title", "body"],
            "purpose": PURPOSE,
            "duration_seconds": 3600,
            **changes,
        }
        return self.owner.approve_grant(self.owner.preview_grant(self.owner.propose(**values)))

    def read(self, agent: AgentService | None = None, **changes) -> dict:
        agent = agent or self.b
        values = {"memory_id": self.d, "version": 1, "fields": ["body"], "purpose": PURPOSE}
        return agent.deliver(agent.prepare_read(**{**values, **changes}))

    def sql(self, statement: str, *values) -> list[tuple]:
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                return conn.execute(statement, values).fetchall()
        finally:
            conn.close()

    def last_audit(self) -> dict:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT * FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
            return dict(row)
        finally:
            conn.close()


def error_code(call, *args, **kwargs) -> str:
    with pytest.raises(HearthError) as caught:
        call(*args, **kwargs)
    return caught.value.code


def decision(**changes) -> dict:
    return {"kind": "decision", "title": D_TITLE, "body": D_BODY, **changes}


@pytest.fixture(autouse=True)
def stop_started_processes() -> Iterator[None]:
    yield
    CoreProcess.kill_all()


@pytest.fixture
def world(tmp_path: Path) -> World:
    path = tmp_path / "data" / "hearth.db"
    clock = Clock()
    token = initialize(Database(path), clock=clock)
    owner = OwnerService(Database(path), token, clock=clock)
    owner.add_purpose(PURPOSE)
    owner.add_provider(PROVIDER)
    a = owner.register_agent(name="agent-a", model_provider=PROVIDER, propose_scopes=[SCOPE])
    b = owner.register_agent(name="agent-b", model_provider=PROVIDER)
    d = old_claim(path, a["agent_id"], scope=SCOPE, now=clock.now, **decision())
    private = owner.add_memory(
        scope=SCOPE, kind="decision", title="Private decision", body=P_BODY
    )
    p = private["memory_id"]
    assert isinstance(d, str) and isinstance(p, str)
    return World(
        path, clock, token, owner, a["agent_id"], a["token"], b["agent_id"], b["token"], d, p
    )
