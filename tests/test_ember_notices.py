"""The service's own words about sources that are not confirmed. Scripted STUB model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from hearth.ember.agent import NOTICES, _with_notices
from tests.ember_site import EmberSite, search

EN, EN_DISPUTED = NOTICES["English"]
ZH, ZH_DISPUTED = NOTICES["Chinese"]
OTHER = "the language of the user's message"
OURS = "user_confirmed"


@pytest.fixture
def site(tmp_path: Path) -> EmberSite:
    return EmberSite(tmp_path)


def sources(*states: Any) -> list[dict[str, Any]]:
    return [{"status": state} for state in states]


def ask(site: EmberSite, conversation: str, question: str, body: str, words: str) -> dict:
    return site.say(conversation, question, lambda _: [search(words)], body)[-1][1]["message"]


def claim(site: EmberSite) -> list[str]:
    """Share ``site.d``, which an agent wrote and the owner has not confirmed."""
    return site.allow(site.d)


def test_the_exact_words():
    assert NOTICES == {
        "English": ("At least one source is unconfirmed.", "At least one source is disputed."),
        # The same two sentences
        "Chinese": (
            "\u81f3\u5c11\u4e00\u6761\u6765\u6e90\u672a\u7ecf\u786e\u8ba4\u3002",
            "\u81f3\u5c11\u4e00\u6761\u6765\u6e90\u6709\u4e89\u8bae\u3002",
        ),
    }


@pytest.mark.parametrize(
    "state", ["agent_claim", "inference", "unverified_import", "", "a future one", None]
)
def test_only_the_owners_confirmation_counts(state: str | None):
    assert _with_notices("x", sources(state), "English") == f"x\n\n{EN}"
    assert _with_notices("x", sources(OURS, state, OURS), "Chinese") == f"x\n\n{ZH}"
    assert _with_notices("x", sources(state), OTHER) == f"x\n\n{EN}"


def test_nothing_is_added_without_a_reason():
    assert _with_notices("x", sources(OURS, OURS), "English") == "x"
    assert _with_notices("x", [], "English") == "x"
    assert _with_notices("", sources("disputed"), "English") == ""


def test_a_dispute_is_told_as_well():
    both = f"x\n\n{EN}\n\n{EN_DISPUTED}"
    assert _with_notices("x", sources(OURS, "disputed"), "English") == both
    assert _with_notices("x", sources("disputed"), "Chinese") == f"x\n\n{ZH}\n\n{ZH_DISPUTED}"


@pytest.mark.parametrize(
    ("text", "added"),
    [
        (f"x\n\n{EN}", []),
        (f"x\n \n{EN}", []),
        (EN, []),
        (f"x\n\n{EN}\n\n{EN_DISPUTED}", []),
        (f"x {EN}", [EN]),
        (f"x\n{EN}", [EN]),  # a line of the last paragraph
        (f"{EN}\n\nx", [EN]),
        (f"x\n\n{EN[:-1]}", [EN]),
        (f"x\n\n{EN.lower()}", [EN]),
        (f"x\n\n{ZH}", [EN]),
        ("It is unconfirmed.", [EN]),
    ],
)
def test_only_the_same_last_paragraph_is_not_repeated(text: str, added: list[str]):
    assert _with_notices(text, sources("agent_claim"), "English") == "\n\n".join([text, *added])


def test_only_the_missing_one_is_added():
    text = f"x\n\n{EN}"
    assert _with_notices(text, sources("disputed"), "English") == f"{text}\n\n{EN_DISPUTED}"


def test_the_notice_is_neither_stored_nor_given_to_the_model(site: EmberSite):
    claim(site)
    conversation = site.conversation()
    answer = ask(site, conversation, "What is the plan?", "Local storage.", "storage")
    assert answer["text"] == f"Local storage.\n\n{EN}"
    for _ in range(2):  # reading does not add it again
        assert site.messages(conversation)[-1] == answer
    site.reopen()
    assert site.messages(conversation)[-1] == answer
    # "What is the storage plan?" and "Local storage."
    question = "\u5b58\u50a8\u65b9\u6848\u662f\u4ec0\u4e48\uff1f"
    body = "\u672c\u5730\u5b58\u50a8\u3002"
    again = ask(site, conversation, question, body, "storage")
    assert again["text"] == f"{body}\n\n{ZH}"
    prompts = "".join(site.model.prompts)
    assert "Local storage." in prompts and body not in prompts
    for notice in (EN, EN_DISPUTED, ZH, ZH_DISPUTED):
        assert notice not in prompts and notice.encode() not in site.bytes_on_disk()


def test_the_status_of_this_moment_counts(site: EmberSite):
    claim(site)
    conversation = site.conversation()
    ask(site, conversation, "What is the plan?", "Local storage.", "storage")
    for status, added in ((OURS, []), ("disputed", [EN, EN_DISPUTED]), (OURS, [])):
        site.owner.call("memory_assert", {"memory_id": site.d, "version": 1, "status": status})
        shown = site.messages(conversation)[-1]
        assert shown["text"] == "\n\n".join(["Local storage.", *added])
        assert shown["sources"][0]["status"] == status


@pytest.mark.parametrize(
    ("question", "notice"),
    [
        ("\u8ba1\u5212\u662f\u4ec0\u4e48\uff1f", ZH),  # "What is the plan?"
        ("What is it?", EN),
        ("Où est-il décidé ?", EN),
    ],
)
def test_an_answer_whose_question_is_on_another_page(site: EmberSite, question: str, notice: str):
    claim(site)
    conversation = site.conversation()
    ask(site, conversation, question, "x", "storage")
    other = "What else?" if notice == ZH else "\u8fd8\u6709\u4ec0\u4e48\uff1f"  # the same
    for _ in range(3):
        site.say(conversation, other, "y")
    answer = site.store.messages(conversation)[1]
    entries = site.store.messages
    # The page begins with the answer, as it can for any value of ``before``.
    site.store.messages = lambda *args: [e for e in entries(*args) if e.seq >= answer.seq]  # type: ignore[method-assign]
    shown = site.messages(conversation)
    assert shown[0]["role"] == "assistant" and shown[0]["text"] == f"x\n\n{notice}"


def test_no_notice_without_the_answer(site: EmberSite):
    grants = claim(site)
    conversation = site.conversation()
    ask(site, conversation, "What is the plan?", "Local storage.", "storage")
    cancelled = site.say(
        conversation, "And now?", lambda _: [search("storage")],
        lambda _: (site.ember.cancel(conversation), "z"),
    )[-1][1]["message"]  # fmt: skip
    assert (cancelled["text"], cancelled["stop_reason"]) == ("", "cancelled")
    site.revoke(grants)
    shown = site.messages(conversation)[1]
    assert shown["withheld"] and not {"text", "sources"} & shown.keys()
