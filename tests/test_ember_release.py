"""When text reaches the gateway, compared with when a revocation was committed.

Real core process, scripted STUB model. Times are taken in this process: a
revocation counts as committed when the owner's call returns.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from tests.ember_site import ANSWER, SECRET, EmberSite, blocked, search


@pytest.fixture
def site(tmp_path: Path) -> EmberSite:
    return EmberSite(tmp_path)


def test_nothing_is_released_after_a_committed_revocation(site: EmberSite):
    """The model keeps writing for up to seven seconds, with the default checks."""
    site.reopen(recheck_seconds=5)
    grants = site.allow()
    committed: list[float] = []
    released: list[float] = []

    def write(call):
        for number in range(140):
            if call.aborted:
                return
            yield f"word {number}"
            if number == 5:
                site.revoke(grants)
                committed.append(time.monotonic())
            time.sleep(0.05)

    def on(event, data):
        if "word" in str(data):
            released.append(time.monotonic())

    events = site.say(site.conversation(), "?", lambda _: [search("codename")], write, on=on)
    late = [moment - committed[0] for moment in released if moment > committed[0]]
    assert not late, f"{len(late)} releases after it, the last {late[-1]:.2f} s later"
    assert events[-1][1]["message"]["reason"] == "sources_withdrawn"


# -- what is held back, and what is not ----------------------------------------------------


def told(events) -> str:
    """Everything the gateway got except the last event."""
    return str(events[:-1])


def test_an_answer_from_memories_is_released_whole_after_the_check(site: EmberSite, monkeypatch):
    site.allow()
    order: list[str] = []
    read = site.ember._memory.read

    def asked(ref):
        order.append("asked")
        return read(ref)

    monkeypatch.setattr(site.ember._memory, "read", asked)
    events = site.say(
        site.conversation(), "The codename?", lambda _: [search("codename")], ANSWER,
        on=lambda event, data: order.append(data.get("status", event)),
    )  # fmt: skip
    assert "delta" not in dict(events) and SECRET not in told(events)
    assert order[order.index("checking") :] == ["checking", "asked", "sources", "done"]
    assert events[-1][1]["message"]["text"] == ANSWER
    # Not even how many were found, which nobody checked again at that point.
    assert all(data["result_count"] is None for event, data in events if event == "tool_call")


def test_a_source_inherited_from_the_context_holds_back_too(site: EmberSite):
    site.allow()
    conversation = site.conversation()
    site.ask(conversation)
    events = site.say(conversation, "Say it again", ANSWER)  # without a search of its own
    assert [data.get("status", event) for event, data in events] == [
        "generating", "checking", "sources", "done",
    ]  # fmt: skip
    assert events[-1][1]["message"]["text"] == ANSWER


def test_text_without_memories_streams_and_never_saw_one(site: EmberSite):
    site.allow()
    site.ask(site.conversation())  # another conversation has one
    count = len(site.model.prompts)
    events = site.say(
        site.conversation(),
        "The codename?",
        lambda _: ["Let me ", "look.", search("codename")],
        ANSWER,
    )
    assert [data["text"] for event, data in events if event == "delta"] == ["Let me ", "look."]
    before, after = site.model.prompts[count:]
    assert "Ivy" not in before and SECRET not in before and SECRET in after
    assert SECRET not in told(events)
    events = site.say(site.conversation(), "Hello", "Good morning!")
    assert [event for event, _ in events] == ["status", "delta", "done"]


@pytest.mark.parametrize("revoked", [False, True])
def test_cancelling_shows_nothing_of_a_held_answer(site: EmberSite, revoked: bool):
    site.reopen(recheck_seconds=1000)
    grants = site.allow()
    conversation = site.conversation()

    def write(call):
        yield ANSWER
        if revoked:
            site.revoke(grants)
        site.ember.cancel(conversation)

    events = site.say(conversation, "The codename?", lambda _: [search("codename")], write)
    message = events[-1][1]["message"]
    assert SECRET not in str(events) and SECRET.encode() not in site.bytes_on_disk()
    if revoked:
        assert message["reason"] == "sources_withdrawn" and "Ivy" not in str(events)
    else:
        assert (message["text"], message["stop_reason"]) == ("", "cancelled")
    assert site.messages(conversation)[-1] == message


def test_no_core_at_the_last_check_withholds_the_finished_answer(site: EmberSite):
    site.reopen(recheck_seconds=1000)
    site.allow()
    conversation = site.conversation()
    events = site.say(
        conversation, "The codename?", lambda _: [search("codename")], ANSWER,
        on=lambda _, data: site.core.stop() if data == {"status": "checking"} else None,
    )  # fmt: skip
    message = events[-1][1]["message"]
    assert message["withheld"] and message["reason"] == "core_unavailable"
    assert SECRET not in str(events) and "Ivy" not in str(events)
    site.core.start()
    assert site.messages(conversation)[-1]["text"] == ANSWER  # after asking the core again


def test_an_error_shows_nothing_of_a_held_answer(site: EmberSite):
    site.reopen(turn_seconds=1.5, recheck_seconds=1000)
    site.allow()
    events = site.say(
        site.conversation(), "The codename?", lambda _: [search("codename")],
        lambda call: blocked(call, threading.Event(), ANSWER),
    )  # fmt: skip
    assert events[-1][1]["code"] == "timeout"
    assert SECRET not in str(events) and "Ivy" not in str(events)


def test_replacing_the_cache_does_not_delay_a_checked_page(site: EmberSite, monkeypatch):
    """Otherwise a page is released long after its first source was checked."""
    site.allow()
    grants = site.allow(site.remember("Poplar", "The codename of Poplar is twelve"))
    conversation = site.conversation()
    site.say(conversation, "?", lambda _: [search("codename")], "Two of them")  # finds both
    release = threading.Event()
    monkeypatch.setattr(site.model, "forget", lambda: release.wait(20))
    site.revoke(grants)
    begun = time.monotonic()
    assert site.messages(conversation)[-1]["reason"] == "sources_withdrawn"
    assert time.monotonic() - begun < 5
    release.set()
