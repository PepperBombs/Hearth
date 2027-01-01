"""Ember's tool loop and what revocation undoes. Real core, scripted STUB model."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from hearth.errors import HearthError
from tests.conftest import error_code
from tests.ember_site import ANSWER, FACT, SECRET, EmberSite, blocked, search
from tests.harness import execute, wait_until

WITHDRAWN = {"withheld": True, "reason": "sources_withdrawn"}


@pytest.fixture
def site(tmp_path: Path) -> EmberSite:
    return EmberSite(tmp_path)


def names(events) -> list[str]:
    return [event for event, _ in events]


def shape(message) -> dict:
    return {k: v for k, v in message.items() if k not in ("message_id", "role", "created_at")}


def start(site: EmberSite, *args, **kwargs) -> tuple[threading.Thread, list]:
    found: list = []
    thread = threading.Thread(target=lambda: found.extend(site.say(*args, **kwargs)), daemon=True)
    thread.start()
    return thread, found


# -- answering ---------------------------------------------------------------------------


def test_an_answer_carries_the_sources_of_the_tool_result(site: EmberSite):
    site.allow()
    conversation = site.conversation()
    events = site.say(
        conversation, "What is the codename?", lambda _: [search("codename")],
        f"{ANSWER} Source: mem_made_up",
    )
    source = {
        "memory_id": site.fact, "title": "Ivy codename", "version": 1, "status": "user_confirmed",
        "scope": None,
    }  # fmt: skip
    assert names(events) == [
        "status", "tool_call", "status", "tool_call", "status", "status", "sources", "done",
    ]  # fmt: skip
    assert [data["status"] for event, data in events if event == "status"] == [
        "generating", "searching", "generating", "checking",
    ]  # fmt: skip
    assert [data["state"] for event, data in events if event == "tool_call"] == [
        "started", "finished",
    ]  # fmt: skip
    assert dict(events)["sources"] == {"sources": [source]}
    message = events[-1][1]["message"]
    assert message["sources"] == [source] and message["stop_reason"] == "complete"
    assert site.messages(conversation)[-1] == message
    assert FACT not in site.model.prompts[0] and FACT in site.model.prompts[1]


@pytest.mark.parametrize("action", ["read", "disclose"])
def test_one_of_the_two_grants_is_not_enough(site: EmberSite, action: str):
    site.allow(site.fact, action)
    nothing = "I found nothing."
    events = site.say(
        site.conversation(), "The codename?", lambda _: [search("codename")], nothing
    )
    assert events[-1][1]["message"]["sources"] == [] and "sources" not in names(events)
    assert SECRET not in "".join(site.model.prompts)
    assert "I found no related memory that I can read" in site.model.prompts[1]
    assert not site.ember._memory.search("Ivy codename")


def test_only_fields_covered_by_both_grants_reach_the_model(site: EmberSite):
    site.allow(site.fact, "read")
    site.allow(site.fact, "disclose", fields=["title"])
    message = site.say(site.conversation(), "?", lambda _: [search("Ivy")], "x")[-1][1]["message"]
    assert message["sources"][0]["title"] == "Ivy codename"
    assert message["sources"][0]["status"] is None
    assert SECRET not in "".join(site.model.prompts)


def test_a_claim_is_marked_as_unconfirmed(site: EmberSite):
    site.allow(site.d)
    events = site.say(site.conversation(), "?", lambda _: [search("storage")], "unconfirmed")
    assert events[-1][1]["message"]["sources"][0]["status"] == "agent_claim"
    assert '\\"confirmed\\": false' in site.model.prompts[1]


def chinese(site: EmberSite) -> str:
    """The usual fact in Chinese, and allowed: "Ivy codename", "The internal codename of the
    Ivy project is staghorn fern 73"."""
    fact = site.remember(
        "\u9752\u85e4\u4ee3\u53f7",
        "\u9752\u85e4\u9879\u76ee\u7684\u5185\u90e8\u4ee3\u53f7\u662f"
        "\u9e7f\u89d2\u8568\u4e03\u5341\u4e09",
    )
    site.allow(fact)
    return fact


CODENAME, WEATHER = "\u4ee3\u53f7", "\u5929\u6c14"  # in Chinese


def test_search_falls_back_to_words_and_pairs_of_characters(site: EmberSite):
    fact = chinese(site)
    reader = site.ember._memory
    for query in (
        CODENAME,
        "\u9752\u85e4\u9879\u76ee \u65e5\u671f",  # "Ivy project date"
        "\u5185\u90e8\u4ee3\u53f7\u662f\u4ec0\u4e48",  # "what is the internal codename"
        "\u300a\u9752\u85e4\u300b\uff0c\u4ee3\u53f7\uff1f",  # both words, with Chinese punctuation
    ):
        assert [item.ref.memory_id for item in reader.search(query)] == [fact], query
    assert reader.search(WEATHER) == [] and reader.search("\uff1f\uff01") == []
    site.allow()  # the English one is found by its words as well
    for query in ("codename", "Ivy date", "what codename"):
        assert [item.ref.memory_id for item in reader.search(query)] == [site.fact], query
    assert reader.search("weather") == [] and reader.search("?!") == []


def test_a_search_uses_both_languages_and_names_that_of_the_answer(site: EmberSite):
    fact = chinese(site)
    reader = site.ember._memory
    for words in (
        ("codename", CODENAME),
        ("code name", "\u5185\u90e8 \u4ee3\u53f7"),  # "internal codename"
        ("x", "\u9752\u85e4\u4ee3\u53f7"),  # the title
    ):
        assert [item.ref.memory_id for item in reader.search(*words)] == [fact], words
    for asked, found, language in (
        ("What is the codename?", CODENAME, "English"),
        ("\u4ee3\u53f7\u662f\u4ec0\u4e48\uff1f", CODENAME, "Chinese"),  # the same question
        ("What’s in “\u9752\u85e4\u4ee3\u53f7”?", CODENAME, "English"),  # a quoted title
        # "What is the API of Hearth?"
        ("Hearth \u7684 API \u662f\u4ec0\u4e48\uff1f", WEATHER, "Chinese"),
        ("What is the weather?", WEATHER, "English"),
        ("Où est-ce ?", WEATHER, "the language of"),
        # "What is the password?" in Japanese
        ("\u6697\u53f7\u306f\u4f55\u3067\u3059\u304b", WEATHER, "the language of"),
    ):  # fmt: skip
        say = site.say(
            site.conversation(), asked, lambda _, words=found: [search("z", chinese=words)], "x"
        )
        prompt = site.model.prompts[-1]
        assert f'answer_in\\": \\"{language}' in prompt and say[-1][0] == "done"
        # The words for an empty result are given in the language of the question.
        # The Chinese says "I found no related memory that I can read".
        chinese_words = (
            "\u6ca1\u6709\u627e\u5230\u6211\u53ef\u4ee5"
            "\u8bfb\u53d6\u7684\u76f8\u5173\u8bb0\u5fc6"
        )
        nothing = chinese_words if language == "Chinese" else "I found no related memory"
        assert (nothing in prompt) is (found == WEATHER)


def test_only_the_search_tool_exists_and_steps_are_bounded(site: EmberSite):
    site.allow()
    site.reopen(model_calls=3)
    before = site.owner.call("memory_search", {"query": "storage"})
    events = site.say(
        site.conversation(), "?",
        lambda _: [search("x", name="memory_add")], lambda _: [search("codename")], "Good",
    )  # fmt: skip
    states = [(d["state"], d["error"]) for e, d in events if e == "tool_call"]
    assert ("failed", "invalid_request") in states and events[-1][0] == "done"
    assert site.model.may_call == [True, True, False]
    assert site.owner.call("memory_search", {"query": "storage"}) == before


def test_memory_content_is_never_stored_except_in_the_answer(site: EmberSite):
    site.allow()
    site.say(site.conversation(), "?", lambda _: [search("codename")], "I found it.")
    data = site.bytes_on_disk()
    assert b"I found it" in data and site.fact.encode() in data
    assert SECRET.encode() not in data and b"Ivy" not in data


# -- revocation ------------------------------------------------------------------------


def test_after_revocation_nothing_is_shown_kept_or_sent_again(site: EmberSite):
    grants = site.allow()
    conversation, other = site.conversation(), site.conversation()
    site.ask(conversation)
    site.ask(other)
    site.say(conversation, "Hello", "Good morning!")  # had the first answer in its context
    assert SECRET.encode() in site.bytes_on_disk()
    site.revoke(grants[:1])

    shown = site.messages(conversation)
    assert [shape(m) for m in shown if m["role"] == "assistant"] == [WITHDRAWN, WITHDRAWN]
    # Seen in one conversation, erased in all of them.
    assert SECRET.encode() not in site.bytes_on_disk()
    assert [shape(m) for m in site.messages(other) if m["role"] == "assistant"] == [WITHDRAWN]
    wait_until(lambda: site.model.log[-1] == "forget")

    for where in (conversation, site.conversation()):
        count = len(site.model.log)
        question = "What is the codename?"
        events = site.say(where, question, lambda _: [search("codename")], "I found nothing.")
        assert events[-1][1]["message"]["sources"] == []
        assert SECRET not in str(site.model.log[count:]) + str(events)


def test_a_recheck_erases_without_anybody_looking(site: EmberSite):
    grants = site.allow()
    site.ask(site.conversation())
    kept = site.conversation()
    site.say(kept, "Hello", "Good morning!")
    site.ember.recheck()
    assert SECRET.encode() in site.bytes_on_disk()  # still allowed
    site.revoke(grants[:1])
    assert site.ember.recheck() == {}  # which names nothing
    assert SECRET.encode() not in site.bytes_on_disk()
    assert site.messages(kept)[-1]["text"] == "Good morning!"
    count = len(site.owner.call("audit_read", {"after": 0, "limit": 1000})["items"])
    site.ember.recheck()  # an erased answer is not asked about again
    assert len(site.owner.call("audit_read", {"after": 0, "limit": 1000})["items"]) <= count + 1


def test_the_next_question_alone_notices_the_revocation(site: EmberSite):
    """Nobody opened the old conversation in between."""
    grants = site.allow()
    conversation = site.conversation()
    site.ask(conversation)
    site.revoke(grants[1:])
    count = len(site.model.log)
    site.say(conversation, "Say it again", "I do not know")
    assert site.model.log[count] == "forget"  # before the model ran
    assert SECRET not in str(site.model.log[count:])
    assert SECRET.encode() not in site.bytes_on_disk()


def test_the_cache_is_replaced_even_for_another_conversation(site: EmberSite):
    grants = site.allow()
    site.ask(site.conversation())
    site.revoke(grants)
    count = len(site.model.log)
    site.say(site.conversation(), "Hello", "Good morning!")
    assert site.model.log[count] == "forget"


def test_answers_without_the_source_stay(site: EmberSite):
    grants = site.allow()
    conversation = site.conversation()
    site.say(conversation, "Hello", "Good morning!")
    site.ask(conversation)
    site.revoke(grants)
    first, second = [m for m in site.messages(conversation) if m["role"] == "assistant"]
    assert first["text"] == "Good morning!" and shape(second) == WITHDRAWN
    site.say(conversation, "Well", "Good")
    assert "Good morning!" in site.model.prompts[-1] and SECRET not in site.model.prompts[-1]


@pytest.mark.parametrize("how", ["delete", "expire", "change"])
def test_other_ways_to_lose_a_source(site: EmberSite, how: str):
    site.allow(duration_seconds=2 if how == "expire" else 3600)
    conversation = site.conversation()
    site.ask(conversation)
    if how == "delete":
        site.owner.call("memory_delete", {"memory_id": site.fact})
    elif how == "expire":
        time.sleep(2.1)
    else:
        new = {**site.memory(title="Ivy codename", body="It has changed"), "expected_version": 1}
        del new["scope"]
        site.owner.call("memory_update", {"memory_id": site.fact, **new})
        site.allow(version=2)
    count = len(site.model.log)
    site.say(conversation, "Do you remember?", "No, I do not")
    assert SECRET not in str(site.model.log[count:])
    shown = [m for m in site.messages(conversation) if m["role"] == "assistant"]
    assert shape(shown[0]) == WITHDRAWN and shown[1]["text"] == "No, I do not"


def test_a_new_grant_does_not_bring_back_an_erased_answer(site: EmberSite):
    grants = site.allow()
    conversation = site.conversation()
    site.ask(conversation)
    site.revoke(grants)
    site.messages(conversation)
    site.allow()
    assert shape(site.messages(conversation)[-1]) == WITHDRAWN


def test_revocation_while_the_answer_is_written(site: EmberSite):
    grants = site.allow()
    conversation, release = site.conversation(), threading.Event()
    thread, events = start(
        site, conversation, "The codename?", lambda _: [search("codename")],
        lambda call: blocked(call, release, "The codename is ", SECRET),
    )  # fmt: skip
    wait_until(lambda: len(site.model.prompts) == 2)
    site.revoke(grants)
    thread.join(10)  # the periodic check ended it; nobody released the stub
    assert not thread.is_alive()
    assert events[-1][0] == "done" and shape(events[-1][1]["message"]) == WITHDRAWN
    assert SECRET not in str(events) and SECRET.encode() not in site.bytes_on_disk()
    wait_until(lambda: site.model.log[-1] == "forget")


def test_revocation_at_the_last_moment_is_seen_by_the_final_check(site: EmberSite):
    site.reopen(recheck_seconds=1000)
    grants = site.allow()

    def revoke_late(event, data):
        if data == {"status": "checking"}:
            site.revoke(grants)

    events = site.say(
        site.conversation(), "The codename?", lambda _: [search("codename")], ANSWER, on=revoke_late
    )
    assert shape(events[-1][1]["message"]) == WITHDRAWN
    assert "sources" not in names(events) and "Ivy" not in str(events)
    assert SECRET not in str(events)


def test_revocation_between_the_search_and_the_model(site: EmberSite):
    grants = site.allow()
    events = site.say(
        site.conversation(), "The codename?", lambda _: [search("codename")], ANSWER,
        on=lambda _, data: site.revoke(grants) if data.get("state") == "finished" else None,
    )  # fmt: skip
    assert shape(events[-1][1]["message"]) == WITHDRAWN
    assert "delta" not in names(events) and SECRET not in "".join(site.model.prompts)


# -- the core cannot be asked ----------------------------------------------------------


def test_without_the_core_nothing_is_shown_or_answered(site: EmberSite):
    site.allow()
    conversation = site.conversation()
    site.say(conversation, "Hello", "Good morning!")
    answer = site.ask(conversation)
    site.core.stop()
    count = len(site.model.log)
    shown = site.messages(conversation)
    assert shown[1]["text"] == "Good morning!"
    assert shape(shown[-1]) == {"withheld": True, "reason": "core_unavailable"}
    assert SECRET not in str(shown)
    assert error_code(site.say, conversation, "The codename?") == "core_unavailable"
    assert len(site.model.log) == count and len(site.messages(conversation)) == 4
    site.core.start()
    assert site.messages(conversation)[-1] == answer  # kept, because nothing was refused


def test_the_core_stops_during_an_answer(site: EmberSite):
    site.allow()
    conversation, release = site.conversation(), threading.Event()
    thread, events = start(
        site, conversation, "The codename?", lambda _: [search("codename")],
        lambda call: blocked(call, release, SECRET),
    )  # fmt: skip
    wait_until(lambda: len(site.model.prompts) == 2)
    site.core.kill()
    thread.join(10)
    assert shape(events[-1][1]["message"]) == {"withheld": True, "reason": "core_unavailable"}
    assert SECRET not in str(events) and SECRET.encode() not in site.bytes_on_disk()


def test_a_disabled_ember_shows_nothing(site: EmberSite):
    site.allow()
    conversation = site.conversation()
    site.ask(conversation)
    site.owner.call("agent_disable", {"agent_id": site.ember_id})
    assert shape(site.messages(conversation)[-1])["reason"] == "core_unavailable"
    assert site.ember.health()["core"] == {"state": "unauthenticated"}
    assert error_code(site.say, conversation, "The codename?") == "core_unavailable"


# -- restart, cancel and limits --------------------------------------------------------


def test_conversations_survive_a_restart_and_so_does_revocation(site: EmberSite):
    grants = site.allow()
    conversation = site.conversation()
    answer = site.ask(conversation)
    site.reopen()
    assert site.messages(conversation)[-1] == answer
    count = len(site.model.log)
    site.say(conversation, "Go on", "Good")
    # The model server may have outlived Ember, so its cache is replaced first.
    assert site.model.log[count] == "forget" and SECRET in site.model.prompts[-1]
    site.revoke(grants)
    site.reopen()
    assert [shape(m) for m in site.messages(conversation)[1::2]] == [WITHDRAWN, WITHDRAWN]
    assert SECRET.encode() not in site.bytes_on_disk()


def test_an_answer_cut_off_by_a_crash_counts_as_failed(site: EmberSite):
    conversation = site.conversation()
    site.store.begin(conversation, "Hello there")
    site.reopen()
    message = site.messages(conversation)[-1]
    assert (message["text"], message["stop_reason"]) == ("", "error")
    site.say(conversation, "Are you there?", "Yes")
    assert "Hello there" not in site.model.prompts[-1]


@pytest.mark.parametrize("how", ["cancel", "gone", "delete"])
def test_ending_an_answer_early(site: EmberSite, how: str):
    conversation, release = site.conversation(), threading.Event()
    left = threading.Event()
    thread, events = start(
        site, conversation, "Write a poem", lambda call: blocked(call, release, "Spring"),
        gone=left.is_set,
    )
    wait_until(lambda: ("delta", {"text": "Spring"}) in events or bool(site.model.log))
    assert site.ember.conversation_get(conversation)["busy"]
    if how == "cancel":
        assert site.ember.cancel(conversation) == {"cancelled": True}
    elif how == "gone":
        left.set()
    else:
        site.ember.conversation_delete(conversation)
    thread.join(10)
    assert not thread.is_alive()
    if how == "delete":
        assert events[-1][1]["code"] == "not_found"
        assert error_code(site.messages, conversation) == "not_found"
        return
    assert events[-1][1]["message"]["stop_reason"] == "cancelled"
    assert site.ember.cancel(conversation) == {"cancelled": False}


def test_time_limit(site: EmberSite):
    site.reopen(turn_seconds=0.2)
    events = site.say(
        site.conversation(), "?", lambda call: blocked(call, threading.Event(), "One")
    )
    assert events[-1][1]["code"] == "timeout"


def test_one_answer_per_conversation_and_one_model_for_all(site: EmberSite):
    first, second, release = site.conversation(), site.conversation(), threading.Event()
    thread, _ = start(site, first, "?", lambda call: blocked(call, release, "One"), "Two")
    wait_until(lambda: bool(site.model.prompts))
    assert error_code(site.ember.send, first, "x", print, bool) == "conversation_busy"
    events: list = []
    waiting = threading.Thread(
        target=site.ember.send,
        args=(second, "?", lambda *event: events.append(event), lambda: False), daemon=True,
    )  # fmt: skip
    waiting.start()
    wait_until(lambda: events == [("status", {"status": "queued"})])
    release.set()
    waiting.join(10)
    thread.join(10)
    assert events[-1][1]["message"]["text"] == "Two"


def test_refusals_before_the_first_event(site: EmberSite):
    conversation = site.conversation()
    assert error_code(site.say, conversation, " \n") == "invalid_request"
    assert error_code(site.say, conversation, "x\ud800") == "invalid_request"
    assert error_code(site.say, conversation, "x" * 4001) == "invalid_request"
    assert error_code(site.say, "conv_" + "0" * 32, "x") == "not_found"
    site.model.now = "unavailable"
    assert error_code(site.say, conversation, "x") == "model_unavailable"
    assert site.messages(conversation) == []


def test_the_title_is_the_users_own_first_words(site: EmberSite):
    site.allow()
    conversation = site.conversation()
    site.ask(conversation)
    site.say(conversation, "Another line", "Good")
    listed = site.ember.conversation_list()["items"][0]
    assert listed["title"] == "What is the codename?" and not listed["busy"]


def test_paging(site: EmberSite):
    conversation = site.conversation()
    for number in range(25):
        site.store.finish(site.store.begin(conversation, f"q{number}"), f"a{number}", "complete")
    page = site.ember.conversation_get(conversation)
    assert len(page["messages"]) == 40 and page["messages"][-1]["text"] == "a24"
    rest = site.ember.conversation_get(conversation, page["before"])
    assert [m["text"] for m in rest["messages"]][:2] == ["q0", "a0"] and rest["before"] is None
    ids = {conversation, *(site.conversation() for _ in range(4))}
    seen, cursor = [], None
    while True:
        listing = site.ember.conversation_list(cursor, 2)
        seen += [item["conversation_id"] for item in listing["items"]]
        cursor = listing["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == 5 and set(seen) == ids


def test_the_audit_shows_ember_and_never_content(site: EmberSite):
    site.allow()
    site.ask(site.conversation())
    rows = [row for row in site.audit() if row["actor_id"] == site.ember_id]
    assert any(row["result"] == "released" and row["memory_id"] == site.fact for row in rows)
    assert SECRET not in str(rows)


def test_a_broken_database_answer_is_not_a_refusal(site: EmberSite):
    """Only the core's own refusal erases. A core that fails does not."""
    site.allow()
    conversation = site.conversation()
    answer = site.ask(conversation)
    execute(site.db, "ALTER TABLE audit_events RENAME TO gone")
    assert shape(site.messages(conversation)[-1])["reason"] == "core_unavailable"
    execute(site.db, "ALTER TABLE gone RENAME TO audit_events")
    assert site.messages(conversation)[-1] == answer
    with pytest.raises(HearthError):
        site.ember.conversation_get("conv_" + "0" * 32)
