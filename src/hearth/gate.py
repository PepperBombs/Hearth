"""The core's serial gate: one database user at a time, the owner first.

An agent's request holds the gate from its final checks until its response has
been handed to the socket. A revocation needs the gate too, so once it returns
no response based on the revoked grant can still be written.
"""

from __future__ import annotations

import sqlite3
import threading
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .errors import StorageError
from .storage import Database


class Gate:
    """A fair, re-entrant lock. Urgent waiters pass all others."""

    def __init__(self, timeout: float) -> None:
        self._timeout = timeout
        self._changed = threading.Condition()
        self._holder: int | None = None
        self._urgent: deque[object] = deque()
        self._normal: deque[object] = deque()

    @contextmanager
    def hold(self, *, urgent: bool = False) -> Iterator[None]:
        me = threading.get_ident()
        if self._holder == me:  # only this thread can have set that
            yield
            return
        queue, ticket = self._urgent if urgent else self._normal, object()
        with self._changed:
            queue.append(ticket)
            try:
                entered = self._changed.wait_for(lambda: self._is_next(ticket), self._timeout)
            finally:
                queue.remove(ticket)
                self._changed.notify_all()
            if not entered:
                raise StorageError("the core is busy")
            self._holder = me
        try:
            yield
        finally:
            with self._changed:
                self._holder = None
                self._changed.notify_all()

    def _is_next(self, ticket: object) -> bool:
        waiting = self._urgent or self._normal
        return self._holder is None and waiting[0] is ticket


class GatedDatabase(Database):
    """Every transaction passes the gate, so none can slip past a delivery."""

    def __init__(self, path: Path, gate: Gate, *, urgent: bool) -> None:
        super().__init__(path)
        self._gate = gate
        self._urgent = urgent

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._gate.hold(urgent=self._urgent), super().transaction() as conn:
            yield conn
