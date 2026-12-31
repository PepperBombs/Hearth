"""Rows as they were written before agents lost the right to write memories.

No agent can make them any more, but they are still in people's databases and keep their
author and status. Tests that are about such a claim store it directly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from hearth import model
from hearth.core import insert_version, validated_content
from hearth.storage import Database, format_time


def old_claim(
    path: Path,
    agent_id: str,
    *,
    kind: str,
    title: str,
    body: str,
    scope: str = "",
    memory_id: str | None = None,
    status: str = "agent_claim",
    now: datetime | None = None,
) -> str:
    """A memory written by an agent, or with ``memory_id`` its next version."""
    moment = format_time(now or datetime.now(UTC))
    content = validated_content(
        kind=kind, title=title, body=body, evidence=None, occurred_at=None
    )
    with Database(path).transaction() as conn:
        version = 1
        if memory_id is None:
            memory_id = model.new_id("mem")
            conn.execute(
                "INSERT INTO memories VALUES (?, ?, 1, ?, ?)", (memory_id, scope, agent_id, moment)
            )
        else:
            version = 1 + conn.execute(
                "SELECT current_version FROM memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()[0]
        insert_version(
            conn, memory_id=memory_id, version=version, author=("agent", agent_id),
            status=status, now=moment, **content,
        )  # fmt: skip
    return memory_id
