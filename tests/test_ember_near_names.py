"""Names that look alike are different words, an ordinary ending is not. STUB model."""

from __future__ import annotations

from pathlib import Path

import pytest

from hearth.ember.memory import lacking
from tests.ember_site import EmberSite
from tests.test_ember_partial import result

NEAR = [
    ("Martin", "Martha"),
    ("Ann", "Anna"),  # one is the beginning of the other
    ("Robert", "Roberts"),  # the ending of a plural, but both are names
    ("Karina", "Karim"),
    ("Stella", "Stellan"),
    ("Orion", "Orient"),
    ("Falcon-3391", "Falcon-3392"),
    ("Anna", "Anna-Lena"),
    ("R2", "R20"),
]
BOTH_WAYS = [*NEAR, *((shared, asked) for asked, shared in NEAR)]


@pytest.mark.parametrize(("asked", "shared"), BOTH_WAYS)
def test_a_near_name_is_missing(asked: str, shared: str):
    text = f"{shared} contract\nThe {shared} contract costs 120 euros."
    assert lacking([f"{asked} contract"], text) == [asked]
    assert lacking([f"{asked}'s contract"], text) == [asked]
    assert lacking([f"{shared} contract"], text) == []
    assert lacking([f"{shared}'s contract"], text) == []
    assert lacking([f"{shared.lower()} contract"], text) == []


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("contract", "contracts"),
        ("box", "boxes"),
        ("bus", "buses"),
        ("battery", "batteries"),
        ("key", "keys"),
        ("copy", "copied"),
        ("copy", "copying"),
        ("start", "started"),
        ("starting", "started"),
        ("store", "stored"),
        ("store", "storing"),
        ("stores", "storing"),
        ("plan", "planned"),
        ("plan", "planning"),
        ("travel", "travelled"),
        ("travel", "traveled"),
        ("agree", "agreed"),
        ("tie", "tying"),
        ("meeting", "meetings"),
        ("owner", "owner's"),
        ("owner", "owner’s"),
    ],
)
def test_an_ordinary_ending_is_the_same_word(one: str, other: str):
    for asked, known in ((one, other), (other, one), (one.capitalize(), other)):
        assert lacking([asked], f"The {known} of Elm.") == []


@pytest.mark.parametrize(
    ("asked", "known"),
    [
        ("art", "start"),  # within a word
        ("car", "care"),
        ("care", "cars"),
        ("hop", "hoped"),
        ("plane", "planned"),
        ("fee", "feed"),
        ("new", "news-letter"),
        ("k", "king"),
        ("princes", "princess"),
        ("contract", "contractor"),
        ("2", "2046"),
        ("v2", "v2s"),
    ],
)
def test_other_words_that_look_alike(asked: str, known: str):
    assert lacking([asked], f"The {known} of Elm.") == [asked]
    assert lacking([known], f"The {asked} of Elm.") == [known]


# Chinese words of the cases below
PROJECT, CODENAME, CONTRACT = "\u9879\u76ee", "\u4ee3\u53f7", "\u5408\u540c"
OF, IS, STOP = "\u7684", "\u662f", "\u3002"
A_YEAR = "\uff0c\u6bcf\u5e74 120 \u6b27\u5143\u3002"  # ", 120 euros a year."
BIRTHDAY = "\u6797\u4e54\u7684\u751f\u65e5\u662f 3 \u6708 14 \u65e5\u3002"


@pytest.mark.parametrize(
    ("query", "text", "missing"),
    [
        # A name in Latin script within Chinese text, with or without a space
        # "Harbor project codename", "The codename of the Harbor (or Harmony) project is 7."
        (f"Harbor{PROJECT}{CODENAME}", f"Harbor {PROJECT}{OF}{CODENAME}{IS} 7{STOP}", []),
        (f"Harbor {PROJECT} {CODENAME}", f"Harbor{PROJECT}{OF}{CODENAME}{IS}7{STOP}", []),
        (f"Harbor{PROJECT}{CODENAME}", f"Harmony{PROJECT}{OF}{CODENAME}{IS}7{STOP}", ["Harbor"]),
        # "Martin contract", "Martha contract, 120 euros a year."
        (f"Martin {CONTRACT}", f"Martha {CONTRACT}{A_YEAR}", ["Martin"]),
        (f"Martin{OF}{CONTRACT}", f"Martin {OF}{CONTRACT}{A_YEAR}", []),
        # "March 14" and "March 1", "Lin Qiao's birthday is March 14."
        ("3\u670814\u65e5", BIRTHDAY, []),
        ("3\u67081\u65e5", BIRTHDAY, ["1"]),
        # Chinese alone is compared as before
        # "Guyu's taste", "Xiaoman's taste", "the taste that Xiaoman likes"
        ("\u8c37\u96e8\u7684\u53e3\u5473", "\u5c0f\u6ee1\u7684\u53e3\u5473", ["\u8c37\u96e8"]),
        ("\u5c0f\u6ee1\u7684\u53e3\u5473", "\u5c0f\u6ee1\u559c\u6b22\u7684\u53e3\u5473", []),
    ],
)
def test_two_scripts_in_one_word(query: str, text: str, missing: list[str]):
    assert lacking([query], text) == missing


@pytest.mark.parametrize(("asked", "shared"), BOTH_WAYS[: len(NEAR)])
def test_the_model_is_told_and_nothing_unshared_shows(tmp_path: Path, asked: str, shared: str):
    site = EmberSite(tmp_path)
    site.allow(site.remember(f"{shared} contract", f"The {shared} contract costs 120 euros."))
    before = result(site, f"{asked} {CONTRACT}", f"{asked} contract")
    assert [(row["title"], row["lacks"]) for row in before["memories"]] == [
        (f"{shared} contract", [asked])
    ]
    assert "lacks" in before["note"]
    site.remember(f"{asked} contract", f"The {asked} contract costs 240 euros.")
    assert result(site, f"{asked} {CONTRACT}", f"{asked} contract") == before
    exact = result(site, f"{shared} {CONTRACT}", f"{shared} contract")
    assert "note" not in exact and all("lacks" not in row for row in exact["memories"])
