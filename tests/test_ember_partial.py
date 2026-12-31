"""What the model is told about memories that match a search only in part. STUB model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hearth.ember.memory import lacking
from tests.ember_site import EmberSite, search

ELM = "The Elm contract\nThe Elm contract costs 120 euros."
TEA = "小满的口味\n小满喜欢喝乌龙茶，不加糖。"


@pytest.mark.parametrize(
    ("queries", "text", "missing"),
    [
        # Another subject, in either language
        (["Ash contract price", "白蜡 合同 价格"], ELM, ["Ash", "price"]),
        (["Guyu's taste", "谷雨 口味"], TEA, ["谷雨"]),
        (["", "谷雨的口味"], TEA, ["谷雨"]),  # words run together
        # The same subject
        (["elm contracts", "榆树 合同"], ELM, []),  # neither case nor ending matters
        (["Xiaoman taste", "小满 口味"], TEA, []),  # asked in the other language
        (["", "小满的口味"], TEA, []),
        # A name kept in its script within a sentence of the other language
        (["谷雨 taste", "谷雨 口味"], TEA, ["谷雨"]),
        (["Ash contract", "Ash 合同"], ELM, ["Ash"]),
        (["", ""], TEA, []),
        (["?!", "。"], TEA, []),
    ],
)
def test_what_a_memory_lacks(queries: list[str], text: str, missing: list[str]):
    assert lacking(queries, text) == missing


@pytest.fixture
def site(tmp_path: Path) -> EmberSite:
    return EmberSite(tmp_path)


def result(site: EmberSite, chinese: str, english: str = "") -> dict:
    """What the model gets from one search."""
    site.say(site.conversation(), "?", lambda _: [search(chinese, english=english)], "x")
    prompt = json.loads(site.model.prompts[-1])
    return json.loads(prompt[-1]["content"])


def test_a_partial_match_is_told(site: EmberSite):
    site.allow(site.remember("小满的口味", "小满喜欢喝乌龙茶。"))
    found = result(site, "谷雨 口味", "Guyu taste")
    assert [row["lacks"] for row in found["memories"]] == [["谷雨"]] and "lacks" in found["note"]
    found = result(site, "小满 口味", "Xiaoman taste")
    assert [row["title"] for row in found["memories"]] == ["小满的口味"]
    assert "note" not in found and "lacks" not in found["memories"][0]


def test_an_unshared_memory_changes_nothing(site: EmberSite):
    """The same words for what is not shared as for what does not exist."""
    site.allow(site.remember("小满的口味", "小满喜欢喝乌龙茶。"))
    before = result(site, "谷雨 口味", "Guyu taste")
    site.remember("谷雨的口味", "谷雨喜欢喝红茶。")
    assert result(site, "谷雨 口味", "Guyu taste") == before
