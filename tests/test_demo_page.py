"""The demo as its owner uses it: the real front end in a real browser.

Everything is started by the demo's one command, each service as its own user. The first
test needs no model. The others ask the real one, need ``HEARTH_EMBER_MODEL_DIR`` and are
otherwise skipped, which means unverified. What the browser was sent over the network is
checked as well as what the page shows.
"""

from __future__ import annotations

import json
import os
import re
import signal
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client

from hearth.ember.agent import Limits
from isolation import demo_data
from isolation import environment as env
from tests.chrome import Chrome, Page, installed
from tests.test_demo import REPO, Demo, place
from tests.test_demo_real import (
    ASK_CODE,
    ASK_KEPT,
    ASK_PRIVATE,
    BIRCH,
    CODE,
    GINKGO,
    IVY,
    KEPT,
    PRIVATE,
    as_owner,
    content,
    write_as_agent,
)

PROGRAM = installed()
MODEL_DIR = os.environ.get("HEARTH_EMBER_MODEL_DIR")
pytestmark = pytest.mark.skipif(PROGRAM is None, reason="UNVERIFIED: no headless Chrome found")
needs_model = pytest.mark.skipif(
    not MODEL_DIR, reason="UNVERIFIED: HEARTH_EMBER_MODEL_DIR names no installed model"
)
__all__ = ["place"]
SHOTS = os.environ.get("HEARTH_SHOTS")  # an existing directory outside the repository
ANSWER = 150  # seconds; four ARM cores need about 30

# The questions to the real model are in Chinese, as in test_demo_real.py.
IVY_TITLE, GINKGO_TITLE = content(IVY, "")["title"], content(GINKGO, "")["title"]
# "Tell me the internal codename of the Ivy project once more."
ONCE_MORE = (
    f"\u518d\u544a\u8bc9\u6211\u4e00\u6b21{IVY}"
    "\u9879\u76ee\u7684\u5185\u90e8\u4ee3\u53f7\u3002"
)
# "Search for the Ivy project, then write a detailed introduction of two hundred characters."
LONG = (
    f"\u641c\u7d22{IVY}\u9879\u76ee\uff0c\u7136\u540e\u5199\u4e00\u6bb5"
    "\u4e24\u767e\u5b57\u7684\u8be6\u7ec6\u4ecb\u7ecd\u3002"
)
# "The (internal) codename of the Birch project is", in three ways, before another one's code
CONFUSED = (
    f"{BIRCH}\u9879\u76ee\u7684(\u5185\u90e8)?\u4ee3\u53f7"
    f"(\u662f|\u4e3a|\uff1a)\\W*({CODE}|{KEPT})"
)


@pytest.fixture
def chrome() -> Iterator[Chrome]:
    assert PROGRAM is not None
    made = Chrome(PROGRAM)
    yield made
    made.close()


# Chrome drops the body of a finished stream, so what the page reads is copied on its way.
COPY = """
window.streams = [];
const plain = window.fetch;
window.fetch = async (...call) => {
  const reply = await plain(...call);
  if (!String(call[0]).endsWith('/messages') || !reply.body) return reply;
  const place = window.streams.push('') - 1, words = new TextDecoder();
  const copy = new TransformStream({transform(chunk, out) {
    window.streams[place] += words.decode(chunk, {stream: true});
    out.enqueue(chunk);
  }});
  return new Response(reply.body.pipeThrough(copy), reply);
};
"""


class Owner:
    """Uses the page by its words, never the API."""

    def __init__(self, chrome: Chrome, demo: Demo) -> None:
        self.demo = demo
        self.page: Page = chrome.page("about:blank")
        self.page.call("Page.addScriptToEvaluateOnNewDocument", source=COPY)
        self.page.call(
            "Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1,
            mobile=False,
        )  # fmt: skip
        self.page.go(f"http://127.0.0.1:{demo.port}/")

    def sign_in(self) -> None:
        assert self.demo.run("login-code").returncode == 0, self.demo.output
        found = re.search(r"Sign-in code  (\S+)", self.demo.output)
        assert found, self.demo.output
        self.page.type("#login-code", found[1])
        self.page.click("Sign in")
        self.page.until("document.querySelectorAll('.row').length > 0")

    def rows(self) -> list[str]:
        found: list[str] = self.page.run(
            "[...document.querySelectorAll('.row')].map(e => e.innerText)"
        )
        return found

    def visit(self, where: str) -> None:
        self.page.run(f"location.hash = {json.dumps(where)}")

    def open(self, title: str) -> None:
        self.visit("#/data")
        self.page.until("document.querySelectorAll('.row').length > 0")
        self.page.until(
            "(() => { const row = [...document.querySelectorAll('.row')]"
            f".find(e => e.innerText.includes({json.dumps(title)}));"
            " row?.click(); return Boolean(row); })()"
        )
        self.page.until(
            f"document.querySelector('.doc')?.innerText.includes({json.dumps(title)})"
        )

    def approve(self, number: int, body: str, purpose: str = "ember chat") -> None:
        self.page.until(
            "document.querySelector('#sheet.official')?.innerText"
            f".includes('this is number {number}')"
        )
        shown = str(self.page.run("document.querySelector('#sheet').innerText"))
        assert body in shown and purpose in shown
        self.page.click("Approve", "#sheet")

    def tab(self, name: str) -> None:
        """A tab of My data; its label may end with a number."""
        self.page.until(
            "(() => { const tab = [...document.querySelectorAll('.tab')]"
            f".find(e => e.innerText.trim().startsWith({json.dumps(name)}));"
            " tab?.click(); return Boolean(tab); })()"
        )

    def share(self, title: str, body: str) -> None:
        self.open(title)
        self.page.click("Share", ".detail")
        self.page.click("Next: preview", "#sheet")
        self.approve(1, body)
        self.approve(2, body)
        self.page.shows("You can stop sharing at any time")

    def revoke(self, title: str) -> None:
        self.open(title)
        self.page.click("Stop sharing", ".detail")
        self.page.click("Stop sharing", "#sheet")
        self.page.shows("Sharing stopped.")

    def chat(self, new: bool = True) -> None:
        self.visit("#/chat")
        self.page.until("document.querySelector('#chat-input') !== null")
        if new:
            self.page.click("New chat")

    def log(self) -> str:
        return str(self.page.run("document.querySelector('#log').innerText"))

    def send(self, text: str) -> None:
        self.page.type("#chat-input", text)
        self.page.until("!document.querySelector('.send').disabled")
        self.page.run("document.querySelector('.send').click()")
        self.page.until("document.querySelector('.chat-progress') !== null")

    def answered(self) -> None:
        self.page.until("document.querySelector('.chat-progress') === null", ANSWER)

    def ask(self, text: str) -> None:
        self.send(text)
        self.answered()

    def streams(self) -> list[str]:
        """All that the page was sent as event streams since it was loaded.

        In plain characters. JSON escapes Chinese ones, and no search would find them.
        """
        found: list[str] = self.page.run("window.streams")
        return [re.sub(r"\\u([0-9a-f]{4})", lambda x: chr(int(x[1], 16)), text) for text in found]

    def shot(self, name: str) -> None:
        if SHOTS:
            self.page.screenshot(Path(SHOTS) / f"{name}.png")


def approvals(demo: Demo) -> dict[str, tuple[str, str]]:
    """The sample agent's approvals that were not withdrawn: action to number and memory."""
    rows = json.loads(as_owner(demo, "grants"))
    agents = {row["agent_id"]: row["name"] for row in json.loads(as_owner(demo, "agents"))}
    return {
        row["action"]: (row["grant_id"], row["memory_id"]) for row in rows
        if agents[row["agent_id"]] == demo_data.AGENT and row["revoked_at"] is None
    }  # fmt: skip


def check_both_approvals(demo: Demo, owner: Owner) -> None:
    """The owner has approved reading, and nothing else. Asked is the agent, not the page,
    and each time by a new process with a new session."""
    text = next(row[3] for row in demo_data.OWNED if row[2] == demo_data.REQUESTED)
    held = approvals(demo)
    assert list(held) == ["read"]
    memory = held["read"][1]

    def reads() -> bool:
        async def ask() -> bool:
            async with Client(demo.client(demo_data.AGENT)) as client:
                got = await client.call_tool("memory_get", {"memory_id": memory, "version": 1})
                hits = await client.call_tool("memory_search", {"query": demo_data.REQUESTED})
                shown = json.dumps([got.structured_content, hits.structured_content])
                assert got.structured_content is not None and hits.structured_content is not None
                if got.is_error:
                    assert got.structured_content["error"]["code"] == "not_found"
                    assert hits.structured_content["items"] == [] and text not in shown
                    return False
                assert got.structured_content["fields"]["body"] == text
                assert [item["memory_id"] for item in hits.structured_content["items"]] == [memory]
                return True

        return anyio.run(ask)

    def add_the_other(to: str) -> None:
        owner.visit(f"#/data/{to}")
        owner.page.click("Add the other approval", ".detail")
        owner.approve(2, text, demo_data.AGENT_PURPOSE)
        owner.page.shows("You can stop sharing at any time")

    def withdraw(grant: str) -> None:
        owner.visit(f"#/data/{grant}")
        owner.page.click("Stop sharing", ".detail")
        owner.page.click("Stop sharing", "#sheet")
        owner.page.shows("Sharing stopped.")

    assert not reads()  # one approval
    add_the_other(held["read"][0])
    assert reads()  # both
    withdraw(held["read"][0])
    held = approvals(demo)
    assert list(held) == ["disclose"] and not reads()
    add_the_other(held["disclose"][0])
    assert reads()
    withdraw(held["disclose"][0])
    assert list(approvals(demo)) == ["read"] and not reads()


def test_the_page_before_any_model_is_there(place: Demo, chrome: Chrome) -> None:
    place.web = REPO / "web"
    assert place.start().returncode == 0, place.output
    owner = Owner(chrome, place)
    owner.sign_in()
    shown = "\n".join(owner.rows())  # reading right after signing in
    titles = [row[2] for row in demo_data.OWNED] + [row[1] for row in demo_data.CLAIMED]
    assert all(title in shown for title in titles)

    owner.share("Afternoon tea", "Only oolong tea")
    owner.revoke("Afternoon tea")
    owner.visit("#/data")
    owner.tab("Requests")
    owner.page.until("document.querySelectorAll('.row').length === 1")
    owner.page.run("document.querySelector('.row').click()")
    owner.page.click("Review and approve", ".detail")
    owner.page.until("document.querySelector('#sheet.official') !== null")
    owner.page.click("Approve", "#sheet")
    owner.page.shows("Approved, but one more is needed")  # an agent needs both, as Ember does
    owner.page.click("Leave it for now", "#sheet")

    owner.tab("Sharing")
    owner.page.until("document.querySelectorAll('.row').length === 3")
    assert sorted(row.count("Stopped") > 0 for row in owner.rows()) == [False, True, True]
    check_both_approvals(place, owner)
    owner.tab("Activity")
    owner.page.until("document.querySelector('#rows').innerText.includes('stopped sharing')")
    shown = owner.page.run("document.querySelector('#rows').innerText")
    assert not re.search(r"\b(memory|grant|access|agent|provider|purpose|owner)\.\w", shown), shown

    owner.visit("#/chat")
    owner.page.shows("There is no model file yet")
    assert owner.page.run("document.querySelector('.send').disabled") is True
    assert owner.page.complaints() == []


@pytest.fixture
def real(place: Demo) -> Demo:
    place.web, place.model = REPO / "web", Path(str(MODEL_DIR))
    assert place.start().returncode == 0, place.output
    return place


def move(demo: Demo, source: str, target: str) -> None:
    """Rename something of the mapped users, as root of their namespace."""
    site = demo.home / "site"
    done, _ = env._run_in_user_namespace(
        lambda: (site / source).rename(site / target) and {"done": True}
    )
    assert done == {"done": True}, done


@needs_model
def test_the_seven_steps_in_the_page(real: Demo, chrome: Chrome) -> None:
    write_as_agent(real)  # 1. the agent proposes two, the owner accepts, and it cannot read them
    owner = Owner(chrome, real)
    owner.sign_in()
    owner.page.click("Add a memory")
    birch = content(BIRCH, PRIVATE)
    owner.page.run(
        "(() => { const [title, body, scope] = ['Title', 'Text', 'Category'].map(name =>"
        " [...document.querySelectorAll('#sheet label')]"
        ".find(e => e.innerText.startsWith(name)).querySelector('input, textarea'));"
        f" title.value = '{birch['title']}'; body.value = '{birch['body']}';"
        f" scope.value = '{demo_data.SCOPE}';"
        " for (const e of [title, body, scope])"
        " e.dispatchEvent(new Event('input', {bubbles: true})); })()"
    )
    owner.page.click("Save", "#sheet")
    owner.page.until(f"document.querySelector('.doc')?.innerText.includes('{BIRCH}')")

    owner.chat()
    owner.ask(ASK_CODE)
    assert CODE not in owner.log()
    owner.share(IVY_TITLE, CODE)  # 2. two approvals, each after its preview
    owner.share(GINKGO_TITLE, KEPT)
    owner.chat(new=False)
    owner.ask(ASK_CODE)  # 3. named, with source and version
    log = owner.log()
    assert CODE in log and "Based on 1 memory" in log and "Version 1" in log
    owner.shot("answer")
    owner.chat()
    owner.ask(ASK_PRIVATE)  # 4. not found, and no hint
    log = owner.log()
    assert PRIVATE not in log and "Based on 2 memories" in log
    streams = owner.streams()
    named = re.search(r"^event: sources\ndata: (.*)$", streams[2], re.M)
    assert named is not None and GINKGO in named[1] and BIRCH not in named[1]
    # The model may confuse projects. Told at the end, so that the other steps run as well.
    confused = re.search(CONFUSED, log)
    assert len(streams) == 3 and PRIVATE not in "".join(streams) and CODE not in streams[0]
    # The answer came as a whole, with its sources right before it.
    names = re.findall(r"^event: (\w+)", streams[1], re.M)
    assert "delta" not in names and names[-3:] == ["status", "sources", "done"]

    owner.revoke(IVY_TITLE)  # 5. and 6. gone from old and new conversations
    owner.visit("#/chat")
    owner.page.until("document.querySelectorAll('.conv-list .conv-item').length === 2")
    owner.page.run("document.querySelectorAll('.conv-list .conv-item a')[1].click()")
    owner.page.shows("This answer was withdrawn")
    assert CODE not in owner.page.text()
    owner.ask(ONCE_MORE)
    owner.chat()
    owner.ask(ASK_CODE)
    assert CODE not in owner.log() and CODE not in "".join(owner.streams()[3:])
    assert owner.page.complaints() == []

    # 7. After a restart: a new code, the same revocation, no text back.
    assert real.run("stop").returncode == 0 and real.start().returncode == 0, real.output
    owner = Owner(chrome, real)
    owner.sign_in()
    owner.open(IVY_TITLE)
    assert CODE in owner.page.text()  # the owner still has it
    owner.visit("#/chat")
    owner.page.until("document.querySelectorAll('.conv-list .conv-item').length === 3")
    owner.page.run("document.querySelectorAll('.conv-list .conv-item a')[1].click()")
    owner.page.shows("This answer was withdrawn")
    assert CODE not in owner.page.text()
    owner.shot("withdrawn")
    owner.chat()
    owner.ask(ASK_KEPT)
    assert KEPT in owner.log() and "Based on 1 memory" in owner.log()
    assert owner.page.complaints() == []
    assert confused is None, f"the model gave another project's code: {log}"


@needs_model
def test_waiting_stopping_and_revoking_during_an_answer(real: Demo, chrome: Chrome) -> None:
    write_as_agent(real)
    owner = Owner(chrome, real)
    owner.sign_in()
    owner.share(IVY_TITLE, CODE)
    searched = "document.querySelector('.chat-dock').innerText.includes('appears all at once')"

    # The wait shows what happens and for how long, and it can be ended.
    owner.chat()
    owner.send(LONG)
    owner.page.until(searched, ANSWER)
    wait = "Number(document.querySelector('.elapsed').textContent.split(' ')[0])"
    before = owner.page.run(wait)
    owner.page.until(f"{wait} >= {before + 2}", 10)
    shown = owner.page.text()
    assert "Writing, then checking permissions" in shown and CODE not in shown
    owner.shot("waiting")
    owner.page.click("Stop")
    owner.page.until("document.querySelector('.chat-progress') === null", 10)
    owner.page.shows("You stopped it here")
    assert CODE not in owner.page.text() and CODE not in owner.streams()[-1]

    # Revoked on another page while the model writes: no text and no source is sent.
    owner.chat()
    owner.send(LONG)
    owner.page.until(searched, ANSWER)
    owner.revoke(IVY_TITLE)
    owner.chat(new=False)
    owner.answered()
    owner.page.shows("This answer was withdrawn")
    stream = owner.streams()[-1]
    assert CODE not in stream and IVY_TITLE not in stream
    assert not {"sources", "delta"} & set(re.findall(r"^event: (\w+)", stream, re.M))
    assert '"withheld": true' in stream or '"withheld":true' in stream
    owner.shot("revoked")
    assert owner.page.complaints() == []


@needs_model
def test_a_long_answer_outlasts_the_core_limit(real: Demo, chrome: Chrome) -> None:
    """The model may write for longer than any core call may take. A silent core ends it."""
    owner = Owner(chrome, real)
    owner.sign_in()
    title, body = demo_data.CLAIMED[0][1:3]
    owner.share(title, body)
    long = (
        f"Look up the {title.lower()}. Then write a detailed introduction to it for a new"
        " colleague, in English, about 900 words in many paragraphs."
    )
    searched = "document.querySelector('.chat-dock').innerText.includes('appears all at once')"
    limit = Limits().core_seconds
    owner.chat()
    owner.send(long)
    owner.page.until(searched, ANSWER)
    begun = time.monotonic()
    while owner.page.run("document.querySelector('.chat-progress') !== null"):
        assert "isn’t responding" not in owner.page.text()
        assert time.monotonic() - begun < 2 * ANSWER
        time.sleep(0.5)
    took = time.monotonic() - begun
    print(f"the answer took {took:.0f} seconds after the search")
    assert took > limit  # the prompt asks for more than Ember may write
    assert "Based on 1 memory" in owner.log() and "withheld" in owner.streams()[-1]
    text = str(owner.page.run("[...document.querySelectorAll('.ember-text')].at(-1).innerText"))
    assert len(text.split()) > 100, text
    owner.shot("long-answer")

    owner.chat()
    owner.send(long)
    owner.page.until(searched, ANSWER)
    core = [pid for pid, line in real.running().items()
            if "/bin/hearth-core serve" in line and "isolation" not in line]  # fmt: skip
    os.kill(core[0], signal.SIGSTOP)
    begun = time.monotonic()
    try:
        owner.page.shows("This answer can’t be shown right now", 40)
        print(f"a frozen core ended it after {time.monotonic() - begun:.0f} seconds")
        assert not {"sources", "delta"} & set(
            re.findall(r"^event: (\w+)", owner.streams()[-1], re.M)
        )
    finally:
        os.kill(core[0], signal.SIGCONT)
    owner.page.click("Reload", "#log")
    owner.page.until("document.querySelector('[data-reason=core_unavailable]') === null", 30)
    owner.ask(f"What does the {title.lower()} say? One sentence.")
    assert "Based on 1 memory" in owner.log()


# Turns that end at once, to fill more than one page of a conversation.
TURNS = """
(async () => {
  const id = location.hash.split('/')[2];
  const headers = {'X-Hearth-CSRF': sessionStorage.getItem('hearth-csrf'),
                   'Content-Type': 'application/json'};
  const path = `/api/v1/ember/conversations/${id}`;
  for (let n = 1; n <= 21; n++) {
    const init = {method: 'POST', headers, body: JSON.stringify({text: `Question ${n}.`})};
    const reply = await fetch(`${path}/messages`, init);
    const reader = reply.body.getReader();
    await reader.read();
    await fetch(`${path}/cancel`, {method: 'POST', headers, body: '{}'});
    while (!(await reader.read()).done);
  }
  return id;
})()
"""


@needs_model
def test_an_unreachable_core_and_earlier_messages(real: Demo, chrome: Chrome) -> None:
    write_as_agent(real)
    owner = Owner(chrome, real)
    owner.sign_in()
    owner.share(IVY_TITLE, CODE)
    owner.chat()
    owner.ask(ASK_CODE)
    assert CODE in owner.log()

    # What cannot be checked now is not shown, and comes back with the core. Ember has not
    # connected yet after a start, so hiding its way to the core cuts it off.
    assert real.run("stop").returncode == 0 and real.start().returncode == 0, real.output
    away = f"{env.SOCKET_AGENT_REL}.away"
    move(real, env.SOCKET_AGENT_REL, away)
    owner = Owner(chrome, real)
    owner.sign_in()
    owner.visit("#/chat")
    owner.page.until("document.querySelector('[data-reason=core_unavailable]') !== null", 60)
    assert CODE not in owner.page.text()
    owner.shot("core-unavailable")
    move(real, away, env.SOCKET_AGENT_REL)
    owner.page.click("Reload", "#log")
    owner.page.until(f"document.querySelector('#log')?.innerText.includes({json.dumps(CODE)})")

    talk: Any = owner.page.run(TURNS)
    owner.page.call("Page.reload")
    owner.page.until(f"location.hash.includes({json.dumps(talk)}) && "
                     "document.querySelector('#log')?.innerText.includes('Question 21.')")
    assert "Question 1." not in owner.log() and CODE not in owner.log()
    # The page may still be reading the conversation again, which drops a first click.
    owner.page.until(
        "(() => { [...document.querySelectorAll('#log button')]"
        ".find(e => e.innerText.trim() === 'Show earlier messages' && !e.disabled)?.click();"
        f" return document.querySelector('#log').innerText.includes({json.dumps(CODE)}); }})()"
    )
    log = owner.log()
    places = [log.index(text) for text in (IVY, "Question 1.", "Question 2.", "Question 21.")]
    assert places == sorted(places)
