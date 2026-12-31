"""What the model is told about memories that match a search only in part. STUB model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hearth.ember.memory import lacking
from tests.ember_site import EmberSite, search

ELM = "The Elm contract\nThe Elm contract costs 120 euros."
# People in Chinese, and "taste": Xiaoman's taste, Xiaoman likes Oolong tea without sugar.
XIAOMAN, GUYU, TASTE = "\u5c0f\u6ee1", "\u8c37\u96e8", "\u53e3\u5473"
OF = "\u7684"
LIKES_OOLONG = f"{XIAOMAN}\u559c\u6b22\u559d\u4e4c\u9f99\u8336"
TEA = f"{XIAOMAN}{OF}{TASTE}\n{LIKES_OOLONG}\uff0c\u4e0d\u52a0\u7cd6\u3002"


@pytest.mark.parametrize(
    ("queries", "text", "missing"),
    [
        # Another subject, in either language
        (["Ash contract price", "\u767d\u8721 \u5408\u540c \u4ef7\u683c"], ELM, ["Ash", "price"]),
        (["Guyu's taste", f"{GUYU} {TASTE}"], TEA, [GUYU]),
        (["", f"{GUYU}{OF}{TASTE}"], TEA, [GUYU]),  # words run together
        # The same subject
        # Neither case nor ending matters
        (["elm contracts", "\u6986\u6811 \u5408\u540c"], ELM, []),
        (["Xiaoman taste", f"{XIAOMAN} {TASTE}"], TEA, []),  # asked in the other language
        (["", f"{XIAOMAN}{OF}{TASTE}"], TEA, []),
        # A name kept in its script within a sentence of the other language
        ([f"{GUYU} taste", f"{GUYU} {TASTE}"], TEA, [GUYU]),
        (["Ash contract", "Ash \u5408\u540c"], ELM, ["Ash"]),
        (["", ""], TEA, []),
        (["?!", "\u3002"], TEA, []),
    ],
)
def test_what_a_memory_lacks(queries: list[str], text: str, missing: list[str]):
    assert lacking(queries, text) == missing


@pytest.fixture
def site(tmp_path: Path) -> EmberSite:
    return EmberSite(tmp_path)


def result(site: EmberSite, chinese: str, english: str = "") -> dict:
    """What the model gets from one search."""
    site.say(site.conversation(), "?", lambda _: [search(english, chinese=chinese)], "x")
    prompt = json.loads(site.model.prompts[-1])
    return json.loads(prompt[-1]["content"])


def test_a_partial_match_is_told(site: EmberSite):
    site.allow(site.remember(f"{XIAOMAN}{OF}{TASTE}", f"{LIKES_OOLONG}\u3002"))
    found = result(site, f"{GUYU} {TASTE}", "Guyu taste")
    assert [row["lacks"] for row in found["memories"]] == [[GUYU]] and "lacks" in found["note"]
    found = result(site, f"{XIAOMAN} {TASTE}", "Xiaoman taste")
    assert [row["title"] for row in found["memories"]] == [f"{XIAOMAN}{OF}{TASTE}"]
    assert "note" not in found and "lacks" not in found["memories"][0]


def test_an_unshared_memory_changes_nothing(site: EmberSite):
    """The same words for what is not shared as for what does not exist."""
    site.allow(site.remember(f"{XIAOMAN}{OF}{TASTE}", f"{LIKES_OOLONG}\u3002"))
    before = result(site, f"{GUYU} {TASTE}", "Guyu taste")
    # "Guyu likes black tea."
    site.remember(f"{GUYU}{OF}{TASTE}", f"{GUYU}\u559c\u6b22\u559d\u7ea2\u8336\u3002")
    assert result(site, f"{GUYU} {TASTE}", "Guyu taste") == before
