"""What the owner sees while the core or the gateway hangs: the real page in Chrome.

The gateway, Ember's server and the core are real. The model is the tests' STUB.
"""

from __future__ import annotations

import os
import signal
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.chrome import Chrome, Page, installed
from tests.ember_site import ANSWER, SECRET, blocked, search
from tests.harness import wait_until
from tests.hung_site import SOON, Stack

PROGRAM = installed()
pytestmark = pytest.mark.skipif(PROGRAM is None, reason="UNVERIFIED: no headless Chrome found")
WEB = Path(__file__).parents[1] / "web"
SILENT = "data service isn’t responding"
TITLE = "Ivy codename"
SHOTS = os.environ.get("HEARTH_SHOTS")  # an existing directory outside the repository
# The page's own limits only matter if the gateway hangs. They are 15 to 65 seconds, so
# the test of them lets the page's long timers run ten times as fast.
HURRY = """
const plain = window.setTimeout;
window.setTimeout = (run, ms, ...more) => plain(run, ms >= 10000 ? ms / 10 : ms, ...more);
"""


class Owner:
    def __init__(self, stack: Stack, chrome: Chrome, script: str = "") -> None:
        self.stack = stack
        self.page: Page = chrome.page("about:blank")
        if script:
            self.page.call("Page.addScriptToEvaluateOnNewDocument", source=script)
        self.page.call(
            "Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1,
            mobile=False,
        )  # fmt: skip
        self.page.go(f"http://127.0.0.1:{stack.entry.port}/")
        self.page.type("#login-code", stack.entry.code())
        self.page.click("Sign in")
        self.rows()

    def rows(self) -> None:
        self.page.until("document.querySelectorAll('.row').length > 0")

    def visit(self, where: str) -> None:
        self.page.run(f"location.hash = '{where}'")

    def shot(self, name: str) -> None:
        if SHOTS:
            self.page.screenshot(Path(SHOTS) / f"{name}.png")

    def ask(self) -> None:
        self.page.type("#chat-input", "What is the codename?")
        self.page.click("Send")


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Stack]:
    made = Stack(tmp_path, WEB)
    yield made
    made.close()


@pytest.fixture
def chrome() -> Iterator[Chrome]:
    assert PROGRAM is not None
    made = Chrome(PROGRAM)
    yield made
    made.close()


def test_my_data_says_so_and_comes_back(stack: Stack, chrome: Chrome) -> None:
    owner = Owner(stack, chrome)
    page = owner.page
    with stack.frozen():
        page.click("Reload")
        page.until("document.querySelector('#rows .error-state') !== null", SOON)
        page.shows(SILENT, SOON)
        page.until("!document.body.innerText.includes('Everything works')", SOON)
        assert "Loading" not in page.text()
        owner.shot("data-silent")
        page.click("Try again", "#rows")
        page.until("document.querySelector('#rows .error-state') !== null", SOON)
    page.click("Try again", "#rows")
    owner.rows()
    page.until(f"!document.body.innerText.includes('{SILENT}')", 20)
    assert page.run("document.querySelector('#login-code') === null")


def test_a_revocation_is_neither_claimed_nor_lost(stack: Stack, chrome: Chrome) -> None:
    owner = Owner(stack, chrome)
    page = owner.page
    owner.visit(f"#/data/{stack.grants[0]}")
    page.shows("Stop sharing")
    with stack.frozen():
        page.click("Stop sharing", ".detail")
        page.click("Stop sharing", "#sheet")
        page.shows("Sharing may not have stopped", SOON)
        text = page.run("document.querySelector('#sheet').innerText")
        assert "Content may still be shared" in text and "Sharing stopped" not in text
        owner.shot("revoke-silent")
        page.click("Reload", "#sheet")
        page.shows("Couldn’t load this", SOON)
    assert stack.ask("GET", "/grants").json["items"][0]["effective_state"] == "active"
    page.click("Try again", ".detail")
    page.click("Stop sharing", ".detail")
    page.click("Stop sharing", "#sheet")
    page.shows("Sharing stopped")


def test_a_chat_tells_the_model_from_the_core(stack: Stack, chrome: Chrome) -> None:
    owner = Owner(stack, chrome)
    page, release = owner.page, threading.Event()

    def write(call):
        yield from blocked(call, release, ANSWER)

    owner.visit("#/chat")
    stack.site.model.script = [lambda _: [search("codename")], ANSWER]
    owner.ask()
    page.shows("Based on 1 memory")

    # The model takes its time, and nothing is blamed for it.
    stack.site.model.script = [lambda _: [search("codename")], write]
    owner.ask()
    page.shows("Writing, then checking permissions")
    page.until("parseInt(document.querySelector('.elapsed')?.innerText) >= 9")
    assert SILENT not in page.text()
    with stack.frozen():
        page.shows("This answer can’t be shown right now", 2 * SOON)
        page.shows(SILENT, SOON)
        page.until("document.querySelector('.chat-progress') === null", SOON)
        # Neither the unfinished answer nor the earlier one, which needs the same memory.
        page.until(
            "document.querySelectorAll('.withheld-card[data-reason=core_unavailable]').length"
            " === 2", SOON,
        )  # fmt: skip
        assert SECRET not in page.text() and TITLE not in page.text()
        owner.shot("chat-silent")
        # A new question is refused at once, and its text is kept.
        owner.ask()
        page.shows("Not sent.", SOON)
        assert page.run("document.querySelector('#chat-input').value") == "What is the codename?"
    page.click("Reload", ".withheld-card")
    page.shows("Based on 1 memory")
    assert SECRET in page.text()


def test_the_page_gives_up_on_a_silent_gateway(stack: Stack, chrome: Chrome) -> None:
    owner = Owner(stack, chrome, HURRY)
    page = owner.page
    assert stack.entry.process is not None
    pid = stack.entry.process.pid
    os.kill(pid, signal.SIGSTOP)
    try:
        page.click("Reload")
        page.shows("Hearth didn’t answer in time", SOON)
        # The late answers of these are nobody's any more.
        page.click("Settings")
        page.click("Sign out")
        page.shows("Hearth didn’t confirm it", SOON)
    finally:
        os.kill(pid, signal.SIGCONT)
    page.type("#login-code", stack.entry.code())
    page.click("Sign in")
    owner.rows()
    wait_until(lambda: stack.ask("GET", "/status").status in (200, 401))
    assert "didn’t answer" not in page.text()
