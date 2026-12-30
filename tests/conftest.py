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

PURPOSE = "project handover"
SCOPE = "project:hearth"
D_TITLE = "存储方案"
D_BODY = "项目决定采用本地存储"
P_BODY = "私人决定：合成的秘密内容"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2027, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@dataclass
class World:
    """Synthetic owner, agents A and B, decision D by A, owner-only record P."""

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

    def grant(self, memory_id: str | None = None, **changes) -> str:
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
    a = owner.register_agent(name="agent-a", model_provider="none", write_scopes=[SCOPE])
    b = owner.register_agent(name="agent-b", model_provider="none")
    writer = AgentService(Database(path), a["token"], clock=clock)
    d = writer.add_memory(scope=SCOPE, **decision())["memory_id"]
    p = owner.add_memory(scope=SCOPE, kind="decision", title="私人决定", body=P_BODY)["memory_id"]
    assert isinstance(d, str) and isinstance(p, str)
    return World(
        path, clock, token, owner, a["agent_id"], a["token"], b["agent_id"], b["token"], d, p
    )
