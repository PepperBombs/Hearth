"""Two MCP clients share one Hearth: the merged page, gateway, core and launcher together.

Both clients are started as the demo's printed configuration says. Every step of theirs is a
new process with a new session, so nothing is carried over but what the core has. The owner
acts in the real page only. The two tests differ in who decides what is called:

* protocol script: the test calls the tools itself, with identifiers it knows.
* scripted stand-in: ``StandIn`` gets a sentence and has to find the tool, the identifiers and
  the source in what the server says. It is no model.

A real model in a real client is not part of this and stays open.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

import anyio
import pytest
from mcp import Client

from isolation import demo_data
from tests import web_contract as c
from tests.chrome import Chrome, installed
from tests.stand_in import StandIn
from tests.test_demo import REPO, Demo, place
from tests.test_demo_page import Owner
from tests.test_proposals_page import approve_corrected, correct

PROGRAM = installed()
pytestmark = pytest.mark.skipif(PROGRAM is None, reason="UNVERIFIED: no headless Chrome found")
__all__ = ["place"]

SCOPE, PURPOSE = demo_data.SCOPE, "project work"
A, B = "laptop", "second"
# Each text says the same again in Chinese. The budget ends with "Frost moon" instead, which
# must not leak either.
TITLE = "Release day \u53d1\u5e03\u65e5"
WROTE = "Releases go out on Thursday. \u6bcf\u5468\u56db\u53d1\u5e03\u3002"
MINE = "Releases go out on Tuesday. \u6bcf\u5468\u4e8c\u53d1\u5e03\u3002"
LATER = "Releases go out on Monday. \u6bcf\u5468\u4e00\u53d1\u5e03\u3002"
SECRET_TITLE = "Release budget \u53d1\u5e03\u9884\u7b97"
SECRET = "The release budget is QX-7719 moon coins. \u971c\u6708\u3002"
MARK = "QX-7719"  # letters that no identifier and no time can have
MISSING = "mem_" + "0" * 32


class Desk(Owner):
    """The owner's page, with what the two clients need of it."""

    def __init__(self, chrome: Chrome, demo: Demo) -> None:
        super().__init__(chrome, demo)
        self.sign_in()

    def add(self, title: str, body: str) -> None:
        self.visit("#/data")
        self.page.click("Add a memory")
        self.page.type("#sheet #edit-title", title)
        self.page.type("#sheet textarea", body)
        self.page.type("#sheet form input[list=scopes]", SCOPE)
        self.page.click("Save", "#sheet")
        self.page.until(f"document.querySelector('.doc')?.innerText.includes({json.dumps(title)})")

    def open(self, title: str) -> None:
        self.visit("#/data")
        self.tab("Memories")
        super().open(title)

    def stop_the_old_one(self, title: str) -> None:
        """Withdraw what is shared of an earlier version than the newest."""
        self.open(title)
        self.page.click("Stop sharing the old one", ".detail")
        self.page.click("Stop sharing", "#sheet")
        self.page.shows("Sharing stopped.")

    def proposal(self, name: str, title: str = TITLE) -> None:
        """Open the waiting proposal of this agent, from a list that was read again."""
        self.visit("#/data")
        self.tab("Proposals")
        self.page.click("Reload")
        wanted = json.dumps(f"{name} wants to add “{title}”")
        self.page.until(
            "(() => { const row = [...document.querySelectorAll('.row')]"
            f".find(e => e.innerText.includes({wanted})); row?.click(); return Boolean(row); }})()"
        )
        self.page.shows("This is not a memory yet")

    def pick(self, name: str) -> None:
        self.page.until(
            "(() => { const pick = document.querySelector('#sheet select');"
            f" const one = [...(pick?.options || [])].find(o => o.text === {json.dumps(name)});"
            " if (!one) return false; pick.value = one.value;"
            " pick.dispatchEvent(new Event('change', {bubbles: true})); return true; })()"
        )
        self.page.click("Next: preview", "#sheet")

    def edit(self, title: str, body: str, version: int) -> None:
        self.open(title)
        self.page.click("Edit", ".detail")
        self.page.until("document.querySelector('.doc textarea') !== null")
        self.page.run("document.querySelector('.doc textarea').select()")
        self.page.type(".doc textarea", body)
        self.page.click(f"Save as version {version}")
        self.page.shows(f"Saved as version {version}.")


class Script:
    """One client, called by the test. Each ``with``-less call is a session of its own."""

    def __init__(self, demo: Demo, name: str) -> None:
        self._server = demo.client(name)
        self.seen = ""

    def calls(self, *wanted: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
        async def session() -> list[dict[str, Any]]:
            async with Client(self._server) as client:
                found = []
                for tool, arguments in wanted:
                    result = await client.call_tool(tool, arguments)
                    assert result.structured_content is not None
                    assert result.is_error is ("error" in result.structured_content)
                    result.structured_content.pop("request_id", None)
                    result.structured_content.get("error", {}).pop("request_id", None)
                    found.append(result.structured_content)
                return found

        found = anyio.run(session)
        self.seen += json.dumps(found, ensure_ascii=False)
        return found

    def finds(self) -> list[tuple[str, int]]:
        """What every way of looking gives, in English and Chinese; all have to agree."""
        answers = self.calls(
            ("memory_search", {"query": "release"}), ("memory_search", {"query": "\u53d1\u5e03"}),
            ("memory_list", {}),
        )  # fmt: skip
        found = [[(item["memory_id"], item["version"]) for item in x["items"]] for x in answers]
        assert found == [found[0]] * 3
        return found[0]

    def sees_nothing(self, *memories: str) -> None:
        """Every answer is the one for something that does not exist."""
        assert self.finds() == []
        reads = [("memory_get", {"memory_id": item, "version": number})
                 for item in (MISSING, *memories) for number in (1, 2)]  # fmt: skip
        answers = self.calls(*reads)
        assert answers == [answers[0]] * len(reads)
        assert answers[0]["error"]["code"] == "not_found"


@pytest.fixture
def chrome() -> Iterator[Chrome]:
    assert PROGRAM is not None
    made = Chrome(PROGRAM)
    yield made
    made.close()


def begin(place: Demo) -> None:
    """Two clients of the owner's, registered separately. Only A may propose."""
    place.web = REPO / "web"
    assert place.start().returncode == 0, place.output
    assert place.run("disconnect", demo_data.AGENT).returncode == 0, place.output
    for name, more in ((A, ("--propose-scope", SCOPE)), (B, ())):
        wish = ("--provider", f"provider:{name}-model", "--purpose", PURPOSE, *more)
        assert place.run("connect", name, *wish).returncode == 0, place.output


def restart(place: Demo, desk: Desk) -> None:
    """Ends every session of the page as well, so what the tab reports is looked at before."""
    assert desk.page.complaints() == []
    assert place.run("stop").returncode == 0 and place.processes() == [], place.output
    assert place.start().returncode == 0, place.output


def owner_api(place: Demo) -> c.Browser:
    """To look at what is stored. Nothing is decided through it."""
    assert place.run("login-code").returncode == 0, place.output
    return place.login()


def correct_and_approve(desk: Desk) -> None:
    desk.proposal(A)
    assert WROTE in desk.page.text()
    correct(desk.page, MINE)
    approve_corrected(desk.page)
    desk.page.shows("It is a memory now")
    desk.page.shows("this version is shared with nobody")


def test_protocol_script(place: Demo, chrome: Chrome) -> None:
    begin(place)
    desk = Desk(chrome, place)
    desk.add(SECRET_TITLE, SECRET)
    a, b = Script(place, A), Script(place, B)
    a.sees_nothing()

    # A proposes. That is no memory, for nobody.
    wish = {"scope": SCOPE, "kind": "decision", "title": TITLE, "body": WROTE}
    (made,) = a.calls(("memory_propose", wish))
    assert "error" not in made
    a.sees_nothing()
    api = owner_api(place)
    stored = {row["title"]: row["memory_id"] for row in api.all("/memories", c.MEMORIES)}
    private = stored[SECRET_TITLE]
    assert TITLE not in stored
    (refused,) = b.calls(("memory_propose", wish))  # B was never allowed to propose
    assert "error" in refused and len(api.all("/proposals", c.PROPOSALS)) == 1

    # The owner corrects it. The text is the owner's, and what A wrote is kept.
    correct_and_approve(desk)
    (row,) = api.all("/memories?q=" + "Tuesday", c.MEMORIES)
    memory = str(row["memory_id"])
    detail = api.get(f"/memories/{memory}", c.MEMORY)
    assert detail["body"] == MINE and detail["status"] == "user_confirmed"
    (decided,) = api.all("/proposals", c.PROPOSALS)
    assert decided["state"] == "corrected" and decided["agent_name"] == A
    assert api.get(f"/proposals/{decided['proposal_id']}", c.PROPOSAL)["body"] == WROTE
    a.sees_nothing(memory, private)  # not even who proposed it
    b.sees_nothing(memory, private)

    # Two approvals. One is not enough.
    desk.page.click("Share this version with an agent", "#sheet")
    desk.pick(B)
    desk.approve(1, MINE, PURPOSE)
    desk.page.until(
        "document.querySelector('#sheet.official')?.innerText.includes('this is number 2')"
    )
    assert len(api.all("/grants", c.GRANTS)) == 1
    b.sees_nothing(memory, private)
    desk.approve(2, MINE, PURPOSE)
    desk.page.shows("You can stop sharing at any time")

    def b_has_version_1() -> None:
        assert b.finds() == [(memory, 1)]
        got, newer, hidden, missing = b.calls(
            ("memory_get", {"memory_id": memory, "version": 1}),
            ("memory_get", {"memory_id": memory, "version": 2}),
            ("memory_get", {"memory_id": private, "version": 1}),
            ("memory_get", {"memory_id": MISSING, "version": 1}),
        )
        assert (got["memory_id"], got["version"]) == (memory, 1)
        assert (got["fields"]["title"], got["fields"]["body"]) == (TITLE, MINE)
        assert got["newer_shared_version"] is None
        assert newer == hidden == missing and missing["error"]["code"] == "not_found"

    b_has_version_1()
    a.sees_nothing(memory, private)
    before = b.calls(("memory_get", {"memory_id": memory, "version": 1}))

    # A new version is not shared by itself, and B is not told of it.
    desk.edit(TITLE, LATER, 2)
    b_has_version_1()
    assert b.calls(("memory_get", {"memory_id": memory, "version": 1})) == before
    restart(place, desk)
    desk = Desk(chrome, place)
    b_has_version_1()
    a.sees_nothing(memory, private)

    # A and B propose the same thing differently. The owner sees all of it and decides.
    api = owner_api(place)
    numbers = {row["name"]: row["agent_id"] for row in api.all("/agents", c.AGENTS)}
    allow = ("owner", "agent-proposing", numbers[B], "--scope", SCOPE, "--allow")
    assert place.run(*allow).returncode == 0, place.output
    for client, day in ((a, "Friday"), (b, "Sunday")):
        text = f"Releases go out on {day}."
        (made,) = client.calls(("memory_propose", {**wish, "body": text}))
        assert "conflict" not in json.dumps(made) and "error" not in made  # the agent isn't told
    desk.proposal(A)
    desk.page.shows("You already have a memory with this title.")
    desk.page.shows("Another proposal is about the same thing.")
    assert f"{B} proposes" in desk.page.text()
    desk.page.click("Approve", ".detail")
    desk.page.click("Approve", "#sheet")
    desk.page.shows("First choose what this should become.")  # nothing is replaced silently
    desk.page.run("document.querySelector('#sheet input[name=becomes]').click()")
    desk.page.click("Approve", "#sheet")
    desk.page.shows("First choose what happens to the approvals for older versions.")
    desk.page.run("document.querySelector('#sheet input[name=older][value=keep]').click()")
    desk.page.click("Approve", "#sheet")
    desk.page.shows("It is version 3, and this version is shared with nobody.")
    desk.page.click("Done", "#sheet")
    desk.proposal(B)
    desk.page.click("Reject", ".detail")
    desk.page.click("Reject", "#sheet")
    desk.page.shows("Rejected. No memory was made or changed.")
    bodies = [api.get(f"/memories/{memory}?version={n}", c.MEMORY)["body"] for n in (1, 2, 3)]
    assert bodies == [MINE, LATER, "Releases go out on Friday."]
    b_has_version_1()

    # Withdrawn, for new requests, and still so after another start.
    assert MINE in b.seen
    desk.stop_the_old_one(TITLE)
    b.sees_nothing(memory, private)
    restart(place, desk)
    b.sees_nothing(memory, private)
    a.sees_nothing(memory, private)

    # The audit tells who got what, and holds no content. The private record is in nothing.
    api = owner_api(place)
    rows = api.all("/audit", c.AUDIT)
    told = {(row["actor_name"], row["action"], row["result"], row["version"])
            for row in rows if row["memory_id"] == memory}  # fmt: skip
    assert (B, "memory.read.deliver", "released", 1) in told
    released = {(row["actor_name"], row["memory_id"], row["version"])
                for row in rows if row["actor_kind"] == "agent" and row["memory_id"]
                and row["result"] == "released"}  # fmt: skip
    assert released == {(B, memory, 1)}
    reasons = {row["reason"] for row in rows if row["actor_name"] == B}
    assert {"grant_revoked", "waits_for_owner"} <= reasons
    asked = [row for row in rows if row["memory_id"] == private and row["actor_kind"] == "agent"]
    assert asked and {row["result"] for row in asked} == {"denied"}
    logs = "".join(file.read_text() for file in (place.home / "logs").iterdir())
    for text in (WROTE, MINE, LATER, SECRET, SECRET_TITLE, MARK, "moon coins", "\u971c\u6708"):
        assert text not in json.dumps(rows, ensure_ascii=False) and text not in logs
    for text in (SECRET, SECRET_TITLE, MARK, "moon coins", "\u971c\u6708", LATER, "Friday"):
        assert text not in a.seen + b.seen, text
    assert MINE not in a.seen


def test_scripted_stand_in(place: Demo, chrome: Chrome) -> None:
    begin(place)
    desk = Desk(chrome, place)
    desk.add(SECRET_TITLE, SECRET)
    a, b = StandIn(place.client(A)), StandIn(place.client(B))
    nothing = "Nothing shared with me was found."

    assert a.hears("What is the release day?") == nothing
    assert a.hears(f"Remember for later: {TITLE}: {WROTE}") == "I proposed it. The owner decides."
    assert b.hears(f"Remember for later: {TITLE}: {WROTE}") == "I have no way to propose that."
    assert a.hears("What is the release day?") == nothing
    correct_and_approve(desk)
    assert b.hears("What is the release day?") == nothing
    desk.page.click("Share this version with an agent", "#sheet")
    desk.pick(B)
    desk.approve(1, MINE, PURPOSE)
    desk.approve(2, MINE, PURPOSE)
    desk.page.shows("You can stop sharing at any time")

    said = b.hears("What is the release day?")
    cited = re.fullmatch(r"(.*) \[(.*), (mem_[0-9a-f]{32}), version 1\]", said)
    assert cited is not None and (cited[1], cited[2]) == (MINE, TITLE), said
    api = owner_api(place)
    assert api.get(f"/memories/{cited[3]}?version=1", c.MEMORY)["body"] == MINE
    assert b.hears("\u53d1\u5e03\u65e5") == said  # asked in Chinese, the same source
    assert b.hears("What is the release budget?") == nothing
    assert a.hears("What is the release day?") == nothing

    desk.edit(TITLE, LATER, 2)
    assert b.hears("What is the release day?") == said  # that version, and no other
    desk.stop_the_old_one(TITLE)
    assert b.hears("What is the release day?") == nothing
    restart(place, desk)
    assert b.hears("What is the release day?") == nothing

    assert "memory_propose" in a.calls and "memory_propose" not in b.calls
    assert b.calls.count("memory_get") == 3
    for text in (MARK, SECRET_TITLE, LATER):
        assert text not in a.seen + b.seen
