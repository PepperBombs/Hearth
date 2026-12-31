"""SQLite access and schema migrations.

Rollback-journal mode is deliberate: the SQLite builds we target include
versions with the WAL-reset corruption bug (fixed in 3.51.3), and several
processes share this file. See docs/DECISIONS.md 006.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from importlib import resources
from pathlib import Path

from .errors import StorageError

BUSY_TIMEOUT_SECONDS = 5.0


def format_time(moment: datetime) -> str:
    """Fixed-width UTC text, so string comparison is time comparison."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@lru_cache(maxsize=1)
def _migrations() -> list[tuple[int, str]]:
    found = []
    for entry in resources.files("hearth").joinpath("migrations").iterdir():
        if entry.name.endswith(".sql"):
            found.append((int(entry.name.split("_", 1)[0]), entry.read_text("utf-8")))
    found.sort()
    if [number for number, _ in found] != list(range(1, len(found) + 1)):
        raise StorageError("migration files are missing or misnumbered")
    return found


def _statements(script: str) -> Iterator[str]:
    pending = ""
    for line in script.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        raise StorageError("migration ends with an incomplete statement")


class Database:
    """Opens one short-lived connection per transaction."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path).absolute()

    def _connect(self) -> sqlite3.Connection:
        try:
            mode = self.path.stat().st_mode
        except OSError:
            raise StorageError("database not found") from None
        if mode & 0o077:
            raise StorageError("database file must not be accessible to group or others")
        conn = sqlite3.connect(
            f"{self.path.as_uri()}?mode=rw",
            uri=True,
            timeout=BUSY_TIMEOUT_SECONDS,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        for pragma in (
            "foreign_keys = ON",
            "journal_mode = DELETE",
            "synchronous = FULL",
            "secure_delete = ON",
            "trusted_schema = OFF",
            "temp_store = MEMORY",
        ):
            conn.execute(f"PRAGMA {pragma}").fetchall()
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """One write-locked transaction, which serialises checks with revocation."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version != len(_migrations()):
                raise StorageError("database schema version does not match this program")
            yield conn
            conn.execute("COMMIT")
        finally:
            # Closing with an open transaction rolls it back.
            conn.close()

    def create(self) -> None:
        """Create an empty private database file; refuses to touch an existing one."""
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            raise StorageError("database already exists") from None
        self.migrate()

    def migrate(self) -> int:
        """Apply pending migrations in one transaction. Returns how many ran.

        A database that already holds a schema is copied first. That copy can
        contain grants revoked later, so it must never be put back into service
        without the restore procedure in docs/SECURITY.md.
        """
        migrations = _migrations()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("PRAGMA user_version").fetchone()[0]
            if current > len(migrations):
                raise StorageError("database was created by a newer version")
            pending = migrations[current:]
            if pending and current:
                self._backup(current)
            for number, script in pending:
                for statement in _statements(script):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {number}")
            conn.execute("COMMIT")
            return len(pending)
        finally:
            conn.close()

    def _backup(self, version: int) -> None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        target = self.path.with_name(f"{self.path.name}.v{version}.{stamp}.bak")
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        source = self._connect()  # a reader is allowed while we hold the reserved lock
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
            source.close()
