"""The databases of the version before, made by that version itself: see baseline/make.py."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from hearth.client import CoreClient
from hearth.ember.store import Store
from hearth.storage import Database

from .ember_site import EmberSite, StubModel
from .harness import CoreProcess

SAMPLES = Path(__file__).parent / "baseline"
IDS: dict[str, Any] = json.loads((SAMPLES / "ids.json").read_text())
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z")
_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_MADE = max(_TIME.findall((SAMPLES / "core.sql").read_text().split('INSERT INTO "grants"')[0]))


def moved(text: str) -> str:
    """The same text as if it had been made just now, so that no approval has expired."""
    by = datetime.now(UTC) - datetime.strptime(_MADE, _FORMAT).replace(tzinfo=UTC)
    by -= timedelta(minutes=5)

    def later(found: re.Match[str]) -> str:
        return (datetime.strptime(found[0], _FORMAT) + by).strftime(_FORMAT)

    return _TIME.sub(later, text)


def load(name: str, path: Path) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)
    conn = sqlite3.connect(path)
    conn.executescript(moved((SAMPLES / name).read_text()))
    conn.close()


class OldSite(EmberSite):
    """A core with that data, upgraded, and an Ember that has not been started yet."""

    def __init__(self, root: Path, ember_provider: str | None = None) -> None:
        self.core = CoreProcess(root / "data", root / "run")
        self.db = root / "data" / "hearth.db"
        load("core.sql", self.db)
        if ember_provider is not None:  # as that version would have it in the same column
            conn = sqlite3.connect(self.db)
            conn.execute("UPDATE agents SET model_provider = ? WHERE name = 'ember'",
                         (ember_provider,))  # fmt: skip
            conn.commit()
            conn.close()
        assert Database(self.db).migrate() == 1
        self.core.start()
        self.owner = self.client("owner", "sample-owner")
        self.state = root / "ember"
        load("ember.sql", self.state / "ember.db")
        self.ember_id, self.ember_token = IDS["agents"]["ember"], "sample-ember"
        self.ids: dict[str, str] = IDS["memories"]
        self.chats: dict[str, str] = IDS["chats"]
        self.b_id, self.d = IDS["agents"]["both"], IDS["memories"]["claim"]
        self.model = StubModel()

    def agent_named(self, name: str) -> CoreClient:
        return self.client("agent", f"sample-{name}")

    def stored(self) -> dict[str, tuple[str, bool]]:
        """The text of every chat's answer on disk, and whether it was erased."""
        conn = sqlite3.connect(self.state / "ember.db")
        rows = conn.execute(
            "SELECT conversation_id, text, withdrawn FROM messages WHERE role = 'assistant'"
            " ORDER BY seq DESC"
        ).fetchall()
        conn.close()
        names = {chat: name for name, chat in self.chats.items()}
        return {names[row[0]]: (row[1], bool(row[2])) for row in rows if row[0] in names}


__all__ = ["IDS", "OldSite", "Store", "load"]
