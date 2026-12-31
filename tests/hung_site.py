"""A core that can be frozen, behind the real gateway process and the real Ember server.

SIGSTOP goes only to the core that this object started. The model is the tests' STUB.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

from hearth.ember.server import EmberServer
from tests.ember_site import EmberSite
from tests.web_harness import Entry

QUESTION = "What is the codename?"
# Longer than any wait for a frozen core (3 seconds, or 6 if it stops during a call), with
# room for a busy machine. Before the limits existed each of these took 60 or more.
SOON = 15.0


class Stack:
    def __init__(self, root: Path, web: Path | None = None) -> None:
        self.site = EmberSite(root)
        self.grants = self.site.allow()
        self.entry = Entry(self.site, root)
        if web is not None:
            self.entry.web = web
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(self.entry.ember_socket))
        listener.listen(16)
        self._server = EmberServer(self.site.ember, listener, os.geteuid())
        self._thread = threading.Thread(target=self._server.run, args=(lambda: None,), daemon=True)
        self._thread.start()
        self.entry.start()
        self.browser = self.entry.browser()

    def close(self) -> None:
        self.thaw()
        self._server.stop()
        self._thread.join(15)
        assert not self._thread.is_alive()

    def freeze(self) -> None:
        os.kill(self.site.core.pid, signal.SIGSTOP)

    def thaw(self) -> None:
        os.kill(self.site.core.pid, signal.SIGCONT)

    @contextmanager
    def frozen(self) -> Iterator[None]:
        """With both connections to the core open and used, as in daily work."""
        assert self.ask("GET", "/memories").status == 200
        assert self.site.ember.health()["core"]["state"] == "ok"
        self.freeze()
        try:
            yield
        finally:
            self.thaw()

    def ask(self, method: str, path: str, body: Any = None, seconds: float = SOON) -> Reply:
        """One request on a connection of its own, so that threads can use it."""
        host = f"127.0.0.1:{self.entry.port}"
        headers = {
            "Host": host, "Origin": f"http://{host}", "Cookie": str(self.browser.cookie),
            "X-Hearth-CSRF": str(self.browser.csrf), "Content-Type": "application/json",
        }  # fmt: skip
        connection = HTTPConnection("127.0.0.1", self.entry.port, timeout=seconds)
        begun = time.monotonic()
        try:
            data = None if method == "GET" else json.dumps(body or {})
            connection.request(method, f"/api/v1{path}", data, headers)
            answer = connection.getresponse()
            text = answer.read().decode()
            taken = time.monotonic() - begun
            # A stream's signs of life would keep the connection's own limit from ending it.
            assert taken < seconds, f"{method} {path}: took {taken:.0f} seconds"
            return Reply(answer.status, text, taken)
        except TimeoutError:
            raise AssertionError(f"{method} {path}: no answer in {seconds} seconds") from None
        finally:
            connection.close()

    def conversation(self) -> str:
        """The path of a new one."""
        made = self.ask("POST", "/ember/conversations").json
        return f"/ember/conversations/{made['conversation_id']}"

    def say(self, path: str, *script: Any, seconds: float = SOON) -> Reply:
        self.site.model.script = list(script)
        return self.ask("POST", f"{path}/messages", {"text": QUESTION}, seconds)


class Reply:
    def __init__(self, status: int, text: str, seconds: float) -> None:
        self.status, self.text, self.seconds = status, text, seconds

    @property
    def json(self) -> Any:
        return json.loads(self.text)

    @property
    def code(self) -> str:
        return str(self.json["error"]["code"])

    @property
    def events(self) -> list[tuple[str, Any]]:
        found = []
        for frame in self.text.split("\n\n"):
            if frame.startswith("event: "):
                name, _, data = frame.removeprefix("event: ").partition("\ndata: ")
                found.append((name, json.loads(data)))
        return found
