"""The owner decides about proposals in the real page, gateway and core. No model is asked.

Lost answers are made in the browser: Chrome drops the request before it is sent, or the
answer after the core has done the work.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.chrome import Chrome, Page, installed
from tests.harness import wait_until
from tests.hung_site import SOON, Stack

PROGRAM = installed()
pytestmark = pytest.mark.skipif(PROGRAM is None, reason="UNVERIFIED: no headless Chrome found")
WEB = Path(__file__).parents[1] / "web"
TITLE = "Backup time"
BODY = "Backups run at two."
MINE = "Backups run at three, I think"


class Desk:
    """The owner's browser, an agent that proposes, and what the core has stored."""

    def __init__(self, stack: Stack, chrome: Chrome) -> None:
        self.stack, self.chrome = stack, chrome

    def tab(self, where: str = "") -> Page:
        page = self.chrome.page(f"http://127.0.0.1:{self.stack.entry.port}/")
        page.call(
            "Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1,
            mobile=False,
        )  # fmt: skip
        page.type("#login-code", self.stack.entry.code())
        page.click("Sign in")
        page.until("document.querySelectorAll('.row').length > 0")
        if where:
            page.run(f"location.hash = '#/data/{where}'")
        return page

    def propose(self, title: str = TITLE) -> str:
        made = self.stack.site.propose(title=title, body=BODY)
        return str(made["proposal_id"])

    def versions(self, title: str = TITLE) -> list[tuple[int, str]]:
        """Every stored version of every memory with this title."""
        found = []
        for item in self.stack.ask("GET", "/memories").json["items"]:
            if item["title"] == title:
                path = f"/memories/{item['memory_id']}"
                for old in self.stack.ask("GET", f"{path}/versions").json["items"]:
                    body = self.stack.ask("GET", f"{path}?version={old['version']}").json["body"]
                    found.append((old["version"], body))
        return found

    def approvals(self) -> list[tuple[str, str]]:
        """Result and reason of every attempt to approve in the audit."""
        return [
            (row["result"], row["reason"])
            for row in self.stack.site.audit() if row["action"] == "proposal.approve"
        ]  # fmt: skip

    def allowed(self) -> int:
        return sum(result == "allowed" for result, _ in self.approvals())


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[Desk]:
    assert PROGRAM is not None
    stack = Stack(tmp_path, WEB)
    chrome = Chrome(PROGRAM)
    yield Desk(stack, chrome)
    chrome.close()
    stack.close()


def approve(page: Page) -> None:
    page.click("Approve", ".detail")
    page.shows("Approve this as it is proposed?")
    page.click("Approve", "#sheet")


def correct(page: Page, text: str = MINE) -> None:
    page.click("Correct first", ".detail")
    page.until("document.querySelector('.doc textarea') !== null")
    page.run("document.querySelector('.doc textarea').select()")
    page.type(".doc textarea", text)


def approve_corrected(page: Page) -> None:
    page.click("Next: check and approve")
    page.shows("Approve this with your changes?")
    page.click("Approve", "#sheet")


def typed(page: Page) -> str:
    return str(page.run("document.querySelector('.doc textarea')?.value"))


def drop(page: Page, stage: str) -> None:
    """Lose the next approval: at "Request" on its way there, at "Response" on its way back."""
    page.call("Fetch.enable", patterns=[{"urlPattern": "*/approve", "requestStage": stage}])


def dropped(page: Page) -> None:
    """Lets go of nothing: the page only ever sees a broken connection."""
    held: list[Any] = []

    def arrived() -> bool:
        page.run("1")  # reads what Chrome has reported meanwhile
        held[:] = [e for e in page.chrome.events if e["method"] == "Fetch.requestPaused"]
        return bool(held)

    wait_until(arrived, SOON)
    (event,) = held
    page.call(
        "Fetch.failRequest", requestId=event["params"]["requestId"], errorReason="ConnectionReset"
    )
    page.call("Fetch.disable")


def sent(page: Page) -> int:
    """How many approvals this tab has tried to send."""
    page.run("1")
    return sum(
        event["method"] == "Network.requestWillBeSent" and event["session"] == page.session
        and event["params"]["request"]["url"].endswith("/approve")
        and event["params"]["request"]["method"] == "POST"
        for event in ({**e, "session": e.get("sessionId")} for e in page.chrome.events)
    )  # fmt: skip


def test_a_proposal_made_meanwhile_is_there_after_a_reload(desk: Desk) -> None:
    page = desk.tab("proposals")
    page.shows("No proposals")
    made = desk.propose()
    page.run("document.dispatchEvent(new Event('visibilitychange'))")
    page.run("new Promise(done => setTimeout(done, 500))")
    assert TITLE not in page.text()  # nothing polls: a known limit
    page.click("Reload")
    page.shows(f"agent-a wants to add “{TITLE}”")
    page.shows("1 proposal, loaded at")
    page.until(
        "document.querySelector('.side [aria-label=\"1 proposal waiting for you\"]') !== null"
    )
    page.run(f"document.querySelector('[data-row={made}]').click()")
    page.shows("This is not a memory yet")
    approve(page)
    page.shows("It is a memory now")
    page.until("document.querySelector('.side .waits') === null")
    assert desk.versions() == [(1, BODY)]
    assert desk.allowed() == 1


@pytest.mark.parametrize("correcting", [False, True], ids=["as it is", "half corrected"])
def test_the_second_of_two_tabs_is_told_that_it_was_decided(desk: Desk, correcting: bool) -> None:
    made = desk.propose()
    one, two = desk.tab(made), desk.tab(made)
    for page in (one, two):
        page.shows("This is not a memory yet")
    if correcting:
        correct(two)
    approve(one)
    one.shows("It is a memory now")
    if correcting:
        approve_corrected(two)
    else:
        approve(two)
    two.shows("This was already decided, so nothing was done now")
    two.shows("You approved this as it was proposed")
    if correcting:
        two.shows("What you typed was not saved.")
        assert MINE in two.text()
    assert desk.versions() == [(1, BODY)]
    assert desk.allowed() == 1
    assert desk.approvals()[1:] and all(result != "allowed" for result, _ in desk.approvals()[1:])


def test_an_approval_whose_answer_is_lost_is_found_and_not_repeated(desk: Desk) -> None:
    page = desk.tab(desk.propose())
    page.shows("This is not a memory yet")
    drop(page, "Response")
    approve(page)
    dropped(page)
    page.shows("your approval did arrive")
    assert desk.allowed() == 1
    page.click("Done", "#sheet")
    page.shows("You approved this as it was proposed")
    # Nothing is left to press that could decide again.
    assert not page.run(
        "[...document.querySelectorAll('button')].some(b => /^(Approve|Reject|Correct first)$/"
        ".test(b.innerText.trim()) && b.offsetParent)"
    )
    page.click("Reload")
    page.shows("You approved this as it was proposed")
    assert sent(page) == 1
    assert desk.versions() == [(1, BODY)]
    assert desk.allowed() == 1 and len(desk.approvals()) == 1


@pytest.mark.parametrize("correcting", [False, True], ids=["as it is", "corrected"])
def test_an_approval_that_never_arrived_can_be_given_again_once(
    desk: Desk, correcting: bool
) -> None:
    page = desk.tab(desk.propose())
    page.shows("This is not a memory yet")
    drop(page, "Request")
    if correcting:
        correct(page)
        approve_corrected(page)
    else:
        approve(page)
    dropped(page)
    page.shows("the proposal is still waiting, and your decision hasn’t arrived")
    assert desk.versions() == [] and desk.approvals() == []
    assert sent(page) == 1  # not again by itself
    if correcting:
        assert typed(page) == MINE
        approve_corrected(page)
    else:
        approve(page)
    page.shows("It is a memory now")
    assert desk.versions() == [(1, MINE if correcting else BODY)]
    assert desk.allowed() == 1 and len(desk.approvals()) == 1


def test_a_silent_core_is_not_asked_and_the_approval_can_be_given_later(desk: Desk) -> None:
    page = desk.tab(desk.propose())
    page.shows("This is not a memory yet")
    page.click("Approve", ".detail")
    page.shows("Approve this as it is proposed?")
    with desk.stack.frozen():
        page.click("Approve", "#sheet")
        page.shows("It wasn’t approved", 2 * SOON)
        page.click("OK", "#sheet")
    page.until("!document.body.innerText.includes('Data service isn’t responding')", 2 * SOON)
    # That was true: the core does not do it afterwards either.
    assert desk.versions() == [] and desk.approvals() == []
    approve(page)
    page.shows("It is a memory now")
    assert desk.versions() == [(1, BODY)]
    assert desk.allowed() == 1 and len(desk.approvals()) == 1
