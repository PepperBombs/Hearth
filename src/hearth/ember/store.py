"""Ember's private conversations.

Retrieved memories are never stored, only which versions an answer depended on.
The text of an answer is stored once it is complete, and erased for good when
one of its sources is found withdrawn.

An answer from before version 2 that depended on a memory does not say which approval it
rested on, so no approval can show it again. It stays hidden, and its text stays until one of
the approvals of that time is found withdrawn. It is erased apart from the later answers, which
rest on later approvals.
"""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import sqlite3
import stat
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..errors import HearthError
from ..protocol import Message
from .memory import Ref

SCHEMA_VERSION = 2
MAX_CONVERSATIONS = 1000
MAX_MESSAGES = 400  # per conversation
MESSAGE_PAGE = 40
TITLE_CHARS = 30
WITHDRAWN = "sources_withdrawn"
OLD = "made_before_upgrade"

_SCHEMA = """
CREATE TABLE conversations (
    conversation_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    conversation_id TEXT NOT NULL REFERENCES conversations ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text TEXT NOT NULL,
    stop_reason TEXT,
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK (withdrawn = 0 OR text = ''),
    created_at TEXT NOT NULL,
    old INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX messages_by_conversation ON messages (conversation_id, seq);
CREATE TABLE sources (
    message_id TEXT NOT NULL REFERENCES messages (message_id) ON DELETE CASCADE,
    memory_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    fields TEXT NOT NULL,
    PRIMARY KEY (message_id, memory_id, version, fields)
);
CREATE INDEX sources_by_memory ON sources (memory_id, version);
"""
_FROM_1 = """
ALTER TABLE messages ADD COLUMN old INTEGER NOT NULL DEFAULT 0;
UPDATE messages SET old = 1 WHERE message_id IN (SELECT message_id FROM sources)
"""


class StoreError(Exception):
    """The state directory or its database cannot be used safely."""


@dataclass(frozen=True)
class Entry:
    seq: int
    message_id: str
    role: str
    text: str
    stop_reason: str | None
    withdrawn: bool
    old: bool  # and dependent on a memory
    created_at: str
    refs: tuple[Ref, ...]


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Store:
    def __init__(self, directory: Path) -> None:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise StoreError(f"{directory} must be a private directory (0700) of this user")
        path = directory / "ember.db"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
        except OSError as error:
            raise StoreError(f"cannot open {path}: {error.strerror}") from None
        if path.stat().st_mode & 0o077:
            raise StoreError(f"{path} must have mode 0600")
        self._guard = _lock(directory)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        for pragma in (
            "foreign_keys = ON",
            # Not PERSIST, and no exclusive locking mode, which acts like it: the journal
            # would keep the text of an erased answer.
            "journal_mode = DELETE",
            "synchronous = FULL",
            "secure_delete = ON",
            "temp_store = MEMORY",
        ):
            self._conn.execute(f"PRAGMA {pragma}").fetchall()
        with self._transaction() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version in (0, 1):
                for statement in (_FROM_1 if version else _SCHEMA).split(";"):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise StoreError("the conversation store was made by another version")

    def close(self) -> None:
        with self._lock:
            self._conn.close()
            os.close(self._guard)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    # -- conversations -----------------------------------------------------------------

    def create(self) -> Message:
        conversation_id, moment = f"conv_{secrets.token_hex(16)}", now()
        with self._transaction() as conn:
            count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            if count >= MAX_CONVERSATIONS:
                raise HearthError("limit_exceeded")
            conn.execute(
                "INSERT INTO conversations VALUES (?, '', ?, ?)", (conversation_id, moment, moment)
            )
        return self.conversation(conversation_id)

    def conversation(self, conversation_id: str) -> Message:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?", (conversation_id,)
            ).fetchone()
        if row is None:
            raise HearthError("not_found")
        return dict(row)

    def conversations(self, cursor: str | None, limit: int) -> tuple[list[Message], str | None]:
        """Newest first. The cursor is the sort key of the last row received."""
        moment, _, last = (cursor or "9 ").partition(" ")
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM conversations WHERE (updated_at, conversation_id) < (?, ?)"
                " ORDER BY updated_at DESC, conversation_id DESC LIMIT ?",
                (moment, last, limit + 1),
            ).fetchall()
        items = [dict(row) for row in rows[:limit]]
        following = None
        if len(rows) > limit:
            following = f"{items[-1]['updated_at']} {items[-1]['conversation_id']}"
        return items, following

    def delete(self, conversation_id: str) -> None:
        with self._transaction() as conn:
            done = conn.execute(
                "DELETE FROM conversations WHERE conversation_id = ?", (conversation_id,)
            )
            if not done.rowcount:
                raise HearthError("not_found")

    # -- messages ----------------------------------------------------------------------

    def begin(self, conversation_id: str, text: str) -> str:
        """Record the user's message and an answer that counts as failed until it is
        finished, so a crash leaves nothing half done."""
        answer, moment = f"msg_{secrets.token_hex(16)}", now()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT c.title, COUNT(m.seq) FROM conversations c LEFT JOIN messages m"
                " USING (conversation_id) WHERE conversation_id = ? GROUP BY conversation_id",
                (conversation_id,),
            ).fetchone()
            if row is None:
                raise HearthError("not_found")
            if row[1] >= MAX_MESSAGES:
                raise HearthError("limit_exceeded")
            for message_id, role, content, reason in (
                (f"msg_{secrets.token_hex(16)}", "user", text, None),
                (answer, "assistant", "", "error"),
            ):
                conn.execute(
                    "INSERT INTO messages"
                    " (message_id, conversation_id, role, text, stop_reason, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (message_id, conversation_id, role, content, reason, moment),
                )
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE conversation_id = ?",
                (row[0] or _title(text), moment, conversation_id),
            )
        return answer

    def depend(self, message_id: str, refs: Iterable[Ref]) -> None:
        """Record sources before the model sees them."""
        with self._transaction() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO sources"
                " SELECT message_id, ?, ?, ? FROM messages WHERE message_id = ?",
                [(ref.memory_id, ref.version, json.dumps(ref.fields), message_id) for ref in refs],
            )

    def finish(self, message_id: str, text: str, stop_reason: str) -> None:
        """Has no effect on an answer that was withdrawn or deleted meanwhile."""
        with self._transaction() as conn:
            conn.execute(
                "UPDATE messages SET text = ?, stop_reason = ?"
                " WHERE message_id = ? AND withdrawn = 0",
                (text, stop_reason, message_id),
            )

    def withdraw(self, ref: Ref, old: bool = False) -> int:
        """Erase every answer, in all conversations, that depended on ``ref``: those from
        before the upgrade, or those since."""
        with self._transaction() as conn:
            done = conn.execute(
                "UPDATE messages SET text = '', withdrawn = 1 WHERE withdrawn = 0"
                " AND old = ? AND message_id"
                " IN (SELECT message_id FROM sources"
                " WHERE memory_id = ? AND version = ? AND fields = ?)",
                (old, ref.memory_id, ref.version, json.dumps(ref.fields)),
            )
            return done.rowcount

    def refs(self, old: bool = False) -> list[Ref]:
        """Every source that an answer still depends on, before the upgrade or since."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT s.memory_id, s.version, s.fields FROM sources s"
                " JOIN messages m USING (message_id) WHERE m.withdrawn = 0 AND m.old = ?",
                (old,),
            ).fetchall()
        return [Ref(row[0], row[1], tuple(json.loads(row[2]))) for row in rows]

    def message(self, message_id: str) -> Entry | None:
        found = self._entries("m.message_id = ?", (message_id,), 1)
        return found[0] if found else None

    def messages(self, conversation_id: str, before: int | None = None) -> list[Entry]:
        """The last page before a position, oldest first."""
        return self._entries(
            "m.conversation_id = ? AND m.seq < ?", (conversation_id, before or 2**62), MESSAGE_PAGE
        )

    def question(self, conversation_id: str, seq: int) -> str | None:
        """What the answer at a position was asked."""
        found = self._entries(
            "m.conversation_id = ? AND m.role = 'user' AND m.seq < ?", (conversation_id, seq), 1
        )
        return found[0].text if found else None

    def history(self, conversation_id: str) -> list[Entry]:
        return self._entries("m.conversation_id = ?", (conversation_id,), MAX_MESSAGES)

    def _entries(self, where: str, values: tuple[object, ...], limit: int) -> list[Entry]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM messages m WHERE {where} ORDER BY m.seq DESC LIMIT ?",
                (*values, limit),
            ).fetchall()
            return [
                Entry(
                    row["seq"], row["message_id"], row["role"], row["text"], row["stop_reason"],
                    bool(row["withdrawn"]), bool(row["old"]), row["created_at"],
                    tuple(
                        Ref(item["memory_id"], item["version"], tuple(json.loads(item["fields"])))
                        for item in self._conn.execute(
                            "SELECT * FROM sources WHERE message_id = ? ORDER BY rowid",
                            (row["message_id"],),
                        )
                    ),
                )
                for row in reversed(rows)
            ]  # fmt: skip


def _lock(directory: Path) -> int:
    """A second Ember must not use the same files. Lasts until closed or exit."""
    fd = os.open(directory / "ember.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise StoreError(f"another Ember is using {directory}") from None
    return fd


def _title(text: str) -> str:
    """The user's own first words. A model-made title could repeat a memory."""
    line = " ".join(text.split())
    return line if len(line) <= TITLE_CHARS else line[:TITLE_CHARS] + "…"
