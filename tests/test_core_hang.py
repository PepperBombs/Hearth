"""A core that hangs instead of ending: what every path does, and what comes after.

The core is real and frozen with SIGSTOP, or a STUB that takes requests and is silent.
"""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from hearth import client as client_module
from hearth.client import CoreClient
from hearth.ember.inference import Call
from hearth.ember.memory import MemoryReader, Ref
from hearth.protocol import Message, success
from hearth.wire import Disconnected, Wire
from tests.conftest import error_code
from tests.ember_site import ANSWER, FACT, SECRET, blocked, search
from tests.harness import blocked_database, database_users, wait_until
from tests.hung_site import SOON, Stack


def look_up(_: Call) -> list[Message]:
    """The model's first step: one search."""
    return [search("codename")]


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Stack]:
    made = Stack(tmp_path)
    yield made
    made.close()


def withheld(message: Message) -> bool:
    """Nothing of the answer or its source is in it, only why."""
    assert not {"text", "sources"} & message.keys()
    return bool(message["withheld"] and message["reason"] == "core_unavailable")


# -- the client, against a stub of the core ----------------------------------------------


class StubCore:
    """STUB. ``answer`` gets each request; what it returns is sent, None is silence."""

    def __init__(self, path: Path, answer: Callable[[Message], Message | None]) -> None:
        self.path, self.answer = path, answer
        self.runs = True  # whether it hangs up on who has nothing to say
        self.requests: list[Message] = []
        self.open: list[socket.socket] = []
        self._listener = socket.socket(socket.AF_UNIX)
        self._listener.bind(str(path))
        self._listener.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()
        for sock in self.open:
            sock.close()

    def _accept(self) -> None:
        while True:
            try:
                sock, _ = self._listener.accept()
            except OSError:
                return
            self.open.append(sock)
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock: socket.socket) -> None:
        wire = Wire(sock)
        try:
            wire.receive(60, idle=True)
            wire.send(success("", {"protocol": 1}), 5)
            while True:
                asked = wire.receive(60, idle=True)
                self.requests.append(asked)
                if (answer := self.answer(asked)) is not None:
                    wire.send(answer, 5)
        except (OSError, Disconnected):
            if self.runs:
                sock.close()


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[Callable[..., StubCore]]:
    made: list[StubCore] = []

    def make(answer: Callable[[Message], Message | None]) -> StubCore:
        made.append(StubCore(tmp_path / "core.sock", answer))
        return made[-1]

    yield make
    for item in made:
        item.close()


def test_a_slow_core_that_runs_gets_its_time(stub) -> None:
    def answer(asked: Message) -> Message:
        time.sleep(client_module.SILENCE_SECONDS + 1.5)
        return success(asked["id"], {"for": asked["method"]})

    core = CoreClient(stub(answer).path, "agent", "x")
    assert core.call("memory_list", {}) == {"for": "memory_list"}


def test_a_late_answer_is_not_taken_for_the_next(stub) -> None:
    late = threading.Event()

    def answer(asked: Message) -> Message:
        if asked["params"].get("query") == "first":
            late.wait(20)
        return success(asked["id"], {"for": asked["params"]["query"]})

    made = stub(answer)
    core = CoreClient(made.path, "agent", "x")
    core.connect()
    with client_module.within(0.5):
        assert error_code(core.call, "memory_search", {"query": "first"}) == "unavailable"
    late.set()
    for query in ("second", "third"):
        assert core.call("memory_search", {"query": query}) == {"for": query}
    assert [asked["params"]["query"] for asked in made.requests] == ["first", "second", "third"]


def test_a_core_that_stops_running_is_noticed_and_asked_nothing(stub) -> None:
    made = stub(lambda _: None)
    core = CoreClient(made.path, "agent", "x")
    core.connect()
    made.runs = False
    before = time.monotonic()
    # It runs no more, so not even the request goes out, and a write surely did not happen.
    assert error_code(core.call, "memory_propose", {}) == "unavailable"
    assert time.monotonic() - before < SOON and made.requests == []
    # It takes the write and then says nothing. Whether it happened is not known.
    made.runs = True
    core = CoreClient(made.path, "agent", "x")
    core.connect()
    made.answer = lambda _: setattr(made, "runs", False)
    assert error_code(core.call, "memory_propose", {}) == "outcome_unknown"
    assert time.monotonic() - before < 2 * SOON
    assert [asked["method"] for asked in made.requests] == ["memory_propose"]  # not sent again


def test_waiting_for_another_thread_is_limited_too(stub) -> None:
    release = threading.Event()

    def answer(asked: Message) -> Message:
        release.wait(20)
        return success(asked["id"], {})

    core = CoreClient(stub(answer).path, "agent", "x")
    core.connect()
    first = threading.Thread(target=core.call, args=("memory_list", {}))
    first.start()
    wait_until(lambda: core.waiting() > 0)
    before = time.monotonic()
    with client_module.within(0.5):
        assert error_code(core.call, "memory_list", {}) == "unavailable"
    assert time.monotonic() - before < 5
    release.set()
    first.join(10)
    assert not first.is_alive() and core.waiting() == 0


def test_who_waits_for_a_turn_learns_at_once_that_the_core_does_not_run(
    stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also if somebody else has the turn, as when a later request got it first."""
    made = stub(lambda _: None)
    core = CoreClient(made.path, "agent", "x")
    core.connect()
    monkeypatch.setattr(client_module, "SILENCE_SECONDS", 6.0)
    with ThreadPoolExecutor(4) as pool:
        first = pool.submit(error_code, core.call, "memory_list", {})
        wait_until(lambda: len(made.requests) == 1)  # it has the turn for six seconds
        others = [pool.submit(error_code, core.call, "memory_propose", {}) for _ in range(3)]
        time.sleep(0.3)
        made.runs = False
        monkeypatch.setattr(client_module, "SILENCE_SECONDS", 0.3)
        assert core.is_alive() is False
        assert [other.result(2) for other in others] == ["unavailable"] * 3
        assert not first.done()
        assert first.result(10) == "unavailable"
    assert [asked["method"] for asked in made.requests] == ["memory_list"]


def test_who_has_no_time_left_does_not_speak_for_others(stack: Stack) -> None:
    core = stack.site.client("agent", stack.site.ember_token)
    core.connect()
    asked = time.monotonic()
    with client_module.within(0):
        assert core.is_alive() is False  # too short to tell
    assert core._pulse.check(asked + SOON, asked) is True


def test_asking_whether_the_core_runs_leaves_no_trace(stack: Stack) -> None:
    site = stack.site

    def entries() -> int:
        return len(site.owner.call("audit_read", {"after": 0, "limit": 1000})["items"])

    reader = MemoryReader(site.client("agent", site.ember_token))
    assert reader.state() == "ok" and stack.ask("GET", "/status").json["core"]["state"] == "ok"
    before = entries()
    for _ in range(10):
        assert reader.state() == "ok"
        assert stack.ask("GET", "/status").json["core"]["state"] == "ok"
    assert entries() == before + 1  # the reading of the audit itself
    # Asked again and again while it is frozen, only one connection stays open.
    core = site.client("owner", site.owner_file.read_text().strip())
    core.connect()
    count = len(os.listdir("/proc/self/fd"))
    stack.freeze()
    for _ in range(2):
        assert core.is_alive() is False
    assert len(os.listdir("/proc/self/fd")) == count + 1
    stack.thaw()
    wait_until(core.is_alive)
    assert len(os.listdir("/proc/self/fd")) == count


# -- what the browser asks for -------------------------------------------------------------


def test_every_read_ends_and_says_that_it_is_the_core(stack: Stack) -> None:
    talk = stack.conversation()
    memory = stack.site.fact
    paths = ("/memories", "/scopes", "/agents", "/grants", "/grant-requests", "/audit",
             f"/memories/{memory}", f"/memories/{memory}/versions")  # fmt: skip
    with stack.frozen(), ThreadPoolExecutor(20) as pool:
        # More at once than there are threads, as when somebody keeps reloading.
        replies = list(pool.map(lambda path: stack.ask("GET", path), paths * 2))
        assert {(reply.status, reply.code) for reply in replies} == {(503, "core_unavailable")}
        for _ in range(2):  # the second time no connection is left that looks well
            status = stack.ask("GET", "/status", seconds=12).json
            assert status["core"]["state"] == "unavailable"
            assert (status["ember"]["state"], status["model"]["state"]) == ("ok", "ok")
        # What needs no core goes on.
        assert stack.ask("GET", "/ember/conversations").seconds < 3
        assert stack.ask("GET", talk).status == 200
        assert stack.ask("GET", "/session").json["authenticated"] is True
    # The same session goes on, without a new code and without a restart.
    wait_until(lambda: stack.ask("GET", "/status").json["core"]["state"] == "ok")
    for path in paths:
        assert stack.ask("GET", path).status == 200


def test_a_core_that_runs_but_waits_answers_by_itself(stack: Stack) -> None:
    """It is not cut off after three seconds. Its own refusal arrives, so nothing is unknown."""
    grant = stack.grants[0]
    assert stack.ask("GET", "/status").json["core"]["state"] == "ok"
    with ThreadPoolExecutor(1) as pool, blocked_database(stack.site.db):
        asked = pool.submit(stack.ask, "POST", f"/grants/{grant}/revoke", {})
        time.sleep(3.5)
        assert stack.ask("GET", "/status").json["core"]["state"] == "unavailable"
        reply = asked.result()
    assert (reply.status, reply.code) == (503, "core_unavailable") and reply.seconds > 4
    assert stack.ask("GET", "/status").json["core"]["state"] == "ok"
    assert grant_states(stack)[grant] == "active"


def test_requests_do_not_pile_up(stack: Stack) -> None:
    assert stack.entry.process is not None
    task = Path(f"/proc/{stack.entry.process.pid}")

    def held() -> tuple[int, int]:
        return len(list((task / "task").iterdir())), len(list((task / "fd").iterdir()))

    def round_of(pool: ThreadPoolExecutor) -> None:
        paths = ["/memories", "/grants", "/status", talk] * 5
        for reply in pool.map(lambda path: stack.ask("GET", path), paths):
            assert reply.status in (200, 503)

    talk = stack.conversation()
    with stack.frozen(), ThreadPoolExecutor(20) as pool:
        round_of(pool)
        threads, files = held()
        round_of(pool)
        time.sleep(0.5)
        assert held()[0] <= threads + 4 and held()[1] <= files + 2
        assert stack.site.core.descriptors() < 40


def test_signing_out_works_while_others_wait(stack: Stack) -> None:
    with stack.frozen(), ThreadPoolExecutor(10) as pool:
        waiting = [pool.submit(stack.ask, "GET", "/memories") for _ in range(10)]
        time.sleep(0.3)
        done = stack.ask("DELETE", "/session")
        assert done.status == 204 and done.seconds < 2
        assert stack.ask("GET", "/memories").code == "unauthenticated"
        assert all(item.result().status == 503 for item in waiting)


# -- writes --------------------------------------------------------------------------------


def grant_states(stack: Stack) -> dict[str, str]:
    rows = stack.ask("GET", "/grants").json["items"]
    return {row["grant_id"]: row["effective_state"] for row in rows}


def test_a_write_that_was_not_sent_is_not_unknown(stack: Stack) -> None:
    memory, grant = stack.site.fact, stack.grants[0]
    new = {"scope": "personal", "kind": "fact", "title": "Synthetic", "body": "Synthetic"}
    with stack.frozen():
        for method, path, body in (
            ("POST", f"/grants/{grant}/revoke", {}),
            ("PATCH", f"/memories/{memory}", {"expected_version": 1, "title": "x"}),
            ("POST", "/memories", new),
            ("DELETE", f"/memories/{memory}", {}),
        ):
            reply = stack.ask(method, path, body)
            assert (reply.status, reply.code) == (503, "core_unavailable")
    time.sleep(0.5)  # a request left in a socket would be carried out now
    assert grant_states(stack)[grant] == "active"
    titles = [row["title"] for row in stack.ask("GET", "/memories").json["items"]]
    assert titles.count("Synthetic") == 0
    assert stack.ask("GET", f"/memories/{memory}").json["current_version"] == 1


def test_a_revocation_that_was_sent_is_unknown_until_it_is_looked_up(stack: Stack) -> None:
    """The core stops while it carries the revocation out, and finishes it later."""
    site, grant = stack.site, stack.grants[0]
    talk = stack.conversation()
    assert SECRET in stack.say(talk, look_up, ANSWER).text.encode().decode("unicode_escape")
    with ThreadPoolExecutor(1) as pool:
        with blocked_database(site.db):
            asked = pool.submit(stack.ask, "POST", f"/grants/{grant}/revoke", {})
            wait_until(lambda: database_users(site.db) == {site.core.pid})
            stack.freeze()
        reply = asked.result()
    assert (reply.status, reply.code) == (504, "outcome_unknown")
    stack.thaw()
    wait_until(lambda: grant_states(stack)[grant] == "revoked")
    rows = site.owner.call("audit_read", {"after": 0, "limit": 1000})["items"]
    done = [row for row in rows if row["grant_id"] == grant and row["action"] == "grant.revoke"]
    assert len(done) == 1  # it was not sent a second time
    last = stack.ask("GET", talk).json["messages"][-1]
    assert last["withheld"] is True and last["reason"] == "sources_withdrawn"
    assert SECRET.encode() not in site.bytes_on_disk()


# -- the chat --------------------------------------------------------------------------------


def test_a_message_is_refused_before_it_is_stored(stack: Stack) -> None:
    talk = stack.conversation()
    with stack.frozen():
        reply = stack.say(talk, look_up, ANSWER)
        assert (reply.status, reply.code) == (503, "core_unavailable")
        assert stack.site.model.prompts == []
    assert stack.ask("GET", talk).json["messages"] == []
    assert stack.say(talk, look_up, ANSWER).events[-1][1]["message"]["withheld"] is False


def test_history_is_withheld_and_not_erased(stack: Stack) -> None:
    talk = stack.conversation()
    stack.say(talk, look_up, ANSWER)
    with stack.frozen():
        reply = stack.ask("GET", talk)
        question, answer = reply.json["messages"]
        assert question["withheld"] is False and withheld(answer)
        assert SECRET not in str(reply.json) and "Ivy codename" not in str(reply.json)
    shown = stack.ask("GET", talk).json["messages"][-1]
    assert shown["text"] == ANSWER and shown["sources"][0]["title"] == "Ivy codename"


@pytest.mark.parametrize("moment", ["search", "writing", "last check"])
def test_an_answer_ends_without_its_text(stack: Stack, moment: str) -> None:
    release = threading.Event()

    def look(_):
        if moment == "search":
            stack.freeze()
        return [search("codename")]

    def write(call):
        if moment == "writing":
            stack.freeze()
            yield from blocked(call, release, ANSWER)
        else:
            yield ANSWER
            if moment == "last check":
                stack.freeze()

    talk = stack.conversation()
    with stack.frozen():
        stack.thaw()
        reply = stack.say(talk, look, write)
        name, data = reply.events[-1]
        if moment == "search":  # nothing was read yet, so there is nothing to withhold
            assert (name, data["code"]) == ("error", "core_unavailable")
        else:
            assert name == "done" and withheld(data["message"])
        text = str(reply.events)
        assert SECRET not in text and "Ivy codename" not in text and "sources" not in text
        # The model is free again, and so is the conversation.
        assert not stack.site.ember._model.locked() and not stack.site.ember._turns
    after = stack.ask("GET", talk).json["messages"][-1]
    assert after["withheld"] is False  # rechecked, not erased
    assert after["text"] == (ANSWER if moment == "last check" else "")
    assert stack.say(talk, look_up, ANSWER).events[-1][1]["message"]["text"] == ANSWER


def test_stopping_works_while_the_core_is_silent(stack: Stack) -> None:
    def look(_):
        stack.freeze()
        return [search("codename")]

    talk = stack.conversation()
    with stack.frozen(), ThreadPoolExecutor(1) as pool:
        stack.thaw()
        running = pool.submit(stack.say, talk, look, ANSWER)
        wait_until(lambda: bool(stack.site.model.prompts))
        time.sleep(0.3)
        assert stack.ask("POST", f"{talk}/cancel").json == {"cancelled": True}
        name, data = running.result().events[-1]
        # Whichever came first, the end is told and shows nothing.
        assert name == "error" or data["message"]["text"] == ""
        assert not stack.site.ember._turns


def test_a_slow_model_is_not_a_silent_core(stack: Stack) -> None:
    """One model call that says nothing for longer than any core call may take."""
    seconds = stack.site.ember._limits.core_seconds + 3

    def write(call):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            assert not call.aborted
            time.sleep(0.1)
        yield ANSWER

    talk = stack.conversation()
    reply = stack.say(talk, look_up, write, seconds=60)
    assert reply.seconds > seconds and ": still working" in reply.text
    message = reply.events[-1][1]["message"]
    assert message["text"] == ANSWER and message["sources"][0]["title"] == "Ivy codename"


def test_silence_is_not_a_decision(stack: Stack) -> None:
    """Asked directly: neither a permission nor a refusal."""
    site = stack.site
    ref = Ref(site.fact, 1, ("title", "body", "assertion_status"))
    reader = MemoryReader(site.client("agent", site.ember_token))
    found = reader.read(ref)
    assert found is not None and found.values["body"] == FACT
    stack.freeze()
    assert error_code(reader.read, ref) == "core_unavailable"
    assert site.ember._consult([ref]) == ({}, False)
    stack.thaw()
    assert reader.read(ref) == found
