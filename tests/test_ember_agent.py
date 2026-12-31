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
        conversation, "代号是什么？", lambda _: [search("代号")], f"{ANSWER}来源：mem_假的"
    )
    source = {
        "memory_id": site.fact, "title": "青藤代号", "version": 1, "status": "user_confirmed",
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
    events = site.say(site.conversation(), "代号？", lambda _: [search("代号")], "没有找到。")
    assert events[-1][1]["message"]["sources"] == [] and "sources" not in names(events)
    assert SECRET not in "".join(site.model.prompts)
    assert "没有找到我可以读取的相关记忆" in site.model.prompts[1]
    assert not site.ember._memory.search("青藤代号")


def test_only_fields_covered_by_both_grants_reach_the_model(site: EmberSite):
    site.allow(site.fact, "read")
    site.allow(site.fact, "disclose", fields=["title"])
    message = site.say(site.conversation(), "?", lambda _: [search("青藤")], "x")[-1][1]["message"]
    assert message["sources"][0]["title"] == "青藤代号" and message["sources"][0]["status"] is None
    assert SECRET not in "".join(site.model.prompts)


def test_a_claim_is_marked_as_unconfirmed(site: EmberSite):
    site.allow(site.d)
    events = site.say(site.conversation(), "?", lambda _: [search("存储")], "未经确认")
    assert events[-1][1]["message"]["sources"][0]["status"] == "agent_claim"
    assert '\\"confirmed\\": false' in site.model.prompts[1]


def test_search_falls_back_to_words_and_pairs_of_characters(site: EmberSite):
    site.allow()
    reader = site.ember._memory
    for query in ("代号", "青藤项目 日期", "内部代号是什么", "《青藤》，代号？"):
        assert [item.ref.memory_id for item in reader.search(query)] == [site.fact], query
    assert reader.search("天气") == [] and reader.search("？！") == []


def test_a_search_uses_both_languages_and_names_that_of_the_answer(site: EmberSite):
    site.allow()
    reader = site.ember._memory
    for words in (("codename", "代号"), ("code name", "内部 代号"), ("x", "青藤代号")):
        assert [item.ref.memory_id for item in reader.search(*words)] == [site.fact], words
    for asked, found, language in (
        ("What is the codename?", "代号", "English"), ("代号是什么？", "代号", "Chinese"),
        ("What’s in “青藤代号”?", "代号", "English"), ("Hearth 的 API 是什么？", "天气", "Chinese"),
        ("What is the weather?", "天气", "English"), ("Où est-ce ?", "天气", "the language of"),
        ("暗号は何ですか", "天气", "the language of"),
    ):  # fmt: skip
        say = site.say(
            site.conversation(), asked, lambda _, words=found: [search(words, english="z")], "x"
        )
        prompt = site.model.prompts[-1]
        assert f'answer_in\\": \\"{language}' in prompt and say[-1][0] == "done"
        # The words for an empty result are given in the language of the question.
        nothing = "没有找到我可以" if language == "Chinese" else "I found no related memory"
        assert (nothing in prompt) is (found == "天气")


def test_only_the_search_tool_exists_and_steps_are_bounded(site: EmberSite):
    site.allow()
    site.reopen(model_calls=3)
    before = site.owner.call("memory_search", {"query": "存"})
    events = site.say(
        site.conversation(), "?",
        lambda _: [search("x", name="memory_add")], lambda _: [search("代号")], "好",
    )  # fmt: skip
    states = [(d["state"], d["error"]) for e, d in events if e == "tool_call"]
    assert ("failed", "invalid_request") in states and events[-1][0] == "done"
    assert site.model.may_call == [True, True, False]
    assert site.owner.call("memory_search", {"query": "存"}) == before


def test_memory_content_is_never_stored_except_in_the_answer(site: EmberSite):
    site.allow()
    site.say(site.conversation(), "?", lambda _: [search("代号")], "我查到了。")
    data = site.bytes_on_disk()
    assert "我查到了".encode() in data and site.fact.encode() in data
    assert SECRET.encode() not in data and "青藤".encode() not in data


# -- revocation ------------------------------------------------------------------------


def test_after_revocation_nothing_is_shown_kept_or_sent_again(site: EmberSite):
    grants = site.allow()
    conversation, other = site.conversation(), site.conversation()
    site.ask(conversation)
    site.ask(other)
    site.say(conversation, "你好", "你好！")  # had the first answer in its context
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
        events = site.say(where, "代号是什么？", lambda _: [search("代号")], "没有找到。")
        assert events[-1][1]["message"]["sources"] == []
        assert SECRET not in str(site.model.log[count:]) + str(events)


def test_a_recheck_erases_without_anybody_looking(site: EmberSite):
    grants = site.allow()
    site.ask(site.conversation())
    kept = site.conversation()
    site.say(kept, "你好", "你好！")
    site.ember.recheck()
    assert SECRET.encode() in site.bytes_on_disk()  # still allowed
    site.revoke(grants[:1])
    assert site.ember.recheck() == {}  # which names nothing
    assert SECRET.encode() not in site.bytes_on_disk()
    assert site.messages(kept)[-1]["text"] == "你好！"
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
    site.say(conversation, "再说一次", "不知道")
    assert site.model.log[count] == "forget"  # before the model ran
    assert SECRET not in str(site.model.log[count:])
    assert SECRET.encode() not in site.bytes_on_disk()


def test_the_cache_is_replaced_even_for_another_conversation(site: EmberSite):
    grants = site.allow()
    site.ask(site.conversation())
    site.revoke(grants)
    count = len(site.model.log)
    site.say(site.conversation(), "你好", "你好！")
    assert site.model.log[count] == "forget"


def test_answers_without_the_source_stay(site: EmberSite):
    grants = site.allow()
    conversation = site.conversation()
    site.say(conversation, "你好", "你好！")
    site.ask(conversation)
    site.revoke(grants)
    first, second = [m for m in site.messages(conversation) if m["role"] == "assistant"]
    assert first["text"] == "你好！" and shape(second) == WITHDRAWN
    site.say(conversation, "嗯", "好")
    assert "你好！" in site.model.prompts[-1] and SECRET not in site.model.prompts[-1]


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
        new = {**site.memory(title="青藤代号", body="代号已换"), "expected_version": 1}
        del new["scope"]
        site.owner.call("memory_update", {"memory_id": site.fact, **new})
        site.allow(version=2)
    count = len(site.model.log)
    site.say(conversation, "还记得吗", "不记得")
    assert SECRET not in str(site.model.log[count:])
    shown = [m for m in site.messages(conversation) if m["role"] == "assistant"]
    assert shape(shown[0]) == WITHDRAWN and shown[1]["text"] == "不记得"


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
        site, conversation, "代号？", lambda _: [search("代号")],
        lambda call: blocked(call, release, "代号是", SECRET),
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
        site.conversation(), "代号？", lambda _: [search("代号")], ANSWER, on=revoke_late
    )
    assert shape(events[-1][1]["message"]) == WITHDRAWN
    assert "sources" not in names(events) and "青藤" not in str(events)
    assert SECRET not in str(events)


def test_revocation_between_the_search_and_the_model(site: EmberSite):
    grants = site.allow()
    events = site.say(
        site.conversation(), "代号？", lambda _: [search("代号")], ANSWER,
        on=lambda _, data: site.revoke(grants) if data.get("state") == "finished" else None,
    )  # fmt: skip
    assert shape(events[-1][1]["message"]) == WITHDRAWN
    assert "delta" not in names(events) and SECRET not in "".join(site.model.prompts)


# -- the core cannot be asked ----------------------------------------------------------


def test_without_the_core_nothing_is_shown_or_answered(site: EmberSite):
    site.allow()
    conversation = site.conversation()
    site.say(conversation, "你好", "你好！")
    answer = site.ask(conversation)
    site.core.stop()
    count = len(site.model.log)
    shown = site.messages(conversation)
    assert shown[1]["text"] == "你好！"
    assert shape(shown[-1]) == {"withheld": True, "reason": "core_unavailable"}
    assert SECRET not in str(shown)
    assert error_code(site.say, conversation, "代号？") == "core_unavailable"
    assert len(site.model.log) == count and len(site.messages(conversation)) == 4
    site.core.start()
    assert site.messages(conversation)[-1] == answer  # kept, because nothing was refused


def test_the_core_stops_during_an_answer(site: EmberSite):
    site.allow()
    conversation, release = site.conversation(), threading.Event()
    thread, events = start(
        site, conversation, "代号？", lambda _: [search("代号")],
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
    assert error_code(site.say, conversation, "代号？") == "core_unavailable"


# -- restart, cancel and limits --------------------------------------------------------


def test_conversations_survive_a_restart_and_so_does_revocation(site: EmberSite):
    grants = site.allow()
    conversation = site.conversation()
    answer = site.ask(conversation)
    site.reopen()
    assert site.messages(conversation)[-1] == answer
    count = len(site.model.log)
    site.say(conversation, "继续", "好")
    # The model server may have outlived Ember, so its cache is replaced first.
    assert site.model.log[count] == "forget" and SECRET in site.model.prompts[-1]
    site.revoke(grants)
    site.reopen()
    assert [shape(m) for m in site.messages(conversation)[1::2]] == [WITHDRAWN, WITHDRAWN]
    assert SECRET.encode() not in site.bytes_on_disk()


def test_an_answer_cut_off_by_a_crash_counts_as_failed(site: EmberSite):
    conversation = site.conversation()
    site.store.begin(conversation, "你好")
    site.reopen()
    message = site.messages(conversation)[-1]
    assert (message["text"], message["stop_reason"]) == ("", "error")
    site.say(conversation, "在吗", "在")
    assert "你好" not in site.model.prompts[-1].split("问候")[-1]  # after the system prompt


@pytest.mark.parametrize("how", ["cancel", "gone", "delete"])
def test_ending_an_answer_early(site: EmberSite, how: str):
    conversation, release = site.conversation(), threading.Event()
    left = threading.Event()
    thread, events = start(
        site, conversation, "写首诗", lambda call: blocked(call, release, "春"), gone=left.is_set
    )
    wait_until(lambda: ("delta", {"text": "春"}) in events or bool(site.model.log))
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
        site.conversation(), "?", lambda call: blocked(call, threading.Event(), "一")
    )
    assert events[-1][1]["code"] == "timeout"


def test_one_answer_per_conversation_and_one_model_for_all(site: EmberSite):
    first, second, release = site.conversation(), site.conversation(), threading.Event()
    thread, _ = start(site, first, "?", lambda call: blocked(call, release, "一"), "二")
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
    assert events[-1][1]["message"]["text"] == "二"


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
    site.say(conversation, "另一句", "好")
    listed = site.ember.conversation_list()["items"][0]
    assert listed["title"] == "代号是什么？" and not listed["busy"]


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
