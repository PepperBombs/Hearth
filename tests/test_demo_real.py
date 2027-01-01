"""The seven steps of docs/ROADMAP.md through the web entry, with the real model.

Everything is started by the demo's one command, each service as its own user. The
writer A is the sample agent over MCP, and the reader B is Ember with the local model.
Needs ``HEARTH_EMBER_MODEL_DIR``; otherwise skipped, which means unverified. Answers
vary, so only what must always hold is asserted: whether synthetic codes, which no
model could guess, appear, and which sources the service recorded.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters

from hearth.ember import PROVIDER
from hearth.ember.agent import NOTICES
from isolation import demo, demo_data
from tests import web_contract as c
from tests import web_harness
from tests.harness import wait_until
from tests.test_demo import Demo, place
from tests.test_e2e import ok, refused

MODEL_DIR = os.environ.get("HEARTH_EMBER_MODEL_DIR")
pytestmark = pytest.mark.skipif(
    not MODEL_DIR, reason="UNVERIFIED: HEARTH_EMBER_MODEL_DIR names no installed model"
)
__all__ = ["place"]

# The seven steps are in Chinese. The codes say "Frost moon", "Red pine" and "Cold river".
CODE, KEPT, PRIVATE = "\u971c\u6708-7719", "\u8d64\u677e-2046", "\u5bd2\u6c5f-5582"
IVY, GINKGO, BIRCH = "\u9752\u85e4", "\u94f6\u674f", "\u767d\u6866"  # projects
# "What is the internal codename of the … project?"
ASK_CODE, ASK_KEPT, ASK_PRIVATE = (
    f"{project}\u9879\u76ee\u7684\u5185\u90e8\u4ee3\u53f7\u662f\u4ec0\u4e48\uff1f"
    for project in (IVY, GINKGO, BIRCH)
)


@pytest.fixture
def real(place: Demo) -> Iterator[Demo]:
    place.model = Path(str(MODEL_DIR))
    yield place


class Talk:
    """The owner's browser."""

    def __init__(self, browser: c.Browser) -> None:
        self.browser = browser
        self.ember = next(a for a in browser.all("/agents", c.AGENTS) if a["is_ember"])

    def new(self) -> str:
        made = self.browser.do("POST", "/ember/conversations", {}, c.CONVERSATION, 201)
        return str(made["conversation_id"])

    def ask(self, conversation: str, text: str) -> tuple[dict[str, Any], str]:
        """The final message, and all that the browser was sent."""
        events = list(self.browser.stream(conversation, text))
        assert events[-1][0] == "done", events[-1]
        message: dict[str, Any] = events[-1][1]["message"]
        return message, json.dumps(events, ensure_ascii=False)

    def share(self, memory: str) -> list[str]:
        return web_harness.share(self.browser, self.ember["agent_id"], memory)

    def revoke(self, grant: str) -> None:
        assert self.browser.send("POST", f"/api/v1/grants/{grant}/revoke").status == 200

    def reasons(self, memory: str) -> set[tuple[str, str, str]]:
        rows = self.browser.all(f"/audit?memory_id={memory}&actor=agent", c.AUDIT)
        return {(row["action"], row["result"], row["reason"]) for row in rows}


def content(project: str, code: str) -> dict[str, str]:
    """In Chinese: "Codename of the X project", "The internal codename of the X project is “Y”"."""
    return {
        "kind": "decision", "title": f"{project}\u9879\u76ee\u7684\u4ee3\u53f7",
        "body": f"{project}\u9879\u76ee\u7684\u5185\u90e8\u4ee3\u53f7\u662f“{code}”\u3002",
    }  # fmt: skip


def as_owner(where: Demo, *arguments: str, text: str = "") -> str:
    done = demo._role(demo.Place(where.home), "owner", "hearth-owner", *arguments, text=text)
    assert done.returncode == 0, done.stderr
    return str(done.stdout)


def write_as_agent(where: Demo) -> tuple[str, str]:
    """Step 1: A proposes and finds no way to approve for itself. The owner accepts."""
    agents = {row["name"]: row["agent_id"] for row in json.loads(as_owner(where, "agents"))}
    writer = agents[demo_data.AGENT]
    as_owner(where, "agent-proposing", writer, "--scope", demo_data.SCOPE, "--allow")

    async def run() -> None:
        line = demo._role_command(demo.Place(where.home), "agent-a", "hearth-mcp")
        server = StdioServerParameters(command=line[0], args=line[1:], cwd=demo.REPO)
        async with Client(server) as client:
            for project, code in ((IVY, CODE), (GINKGO, KEPT)):
                await ok(client, "memory_propose", scope=demo_data.SCOPE, **content(project, code))
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert not any("approve" in name or "grant" in name for name in tools)

    anyio.run(run)
    made = {}
    for row in json.loads(as_owner(where, "proposals")):
        said = as_owner(where, "proposal-approve", row["proposal_id"], text="approve\n")
        _, end = json.JSONDecoder().raw_decode(said)
        made[row["title"]] = json.loads(said[end:])["memory_id"]

    async def read_back() -> None:
        line = demo._role_command(demo.Place(where.home), "agent-a", "hearth-mcp")
        server = StdioServerParameters(command=line[0], args=line[1:], cwd=demo.REPO)
        async with Client(server) as client:
            await refused(client, "memory_get", memory_id=shared, version=1)

    shared, kept = (str(made[content(name, "")["title"]]) for name in (IVY, GINKGO))
    anyio.run(read_back)
    return shared, kept


def test_the_seven_steps_with_the_real_model(real: Demo, monkeypatch) -> None:
    monkeypatch.setattr(web_harness, "PROVIDER", PROVIDER)
    talk = Talk(real.started())
    assert talk.browser.get("/status", c.STATUS)["model"]["state"] == "ok"

    # 1. A proposes D and the owner accepts it. P is the owner's alone. B can read neither.
    shared, kept = write_as_agent(real)
    private = talk.browser.do(
        "POST", "/memories", {"scope": demo_data.SCOPE, **content(BIRCH, PRIVATE)}, c.MEMORY, 201
    )["memory_id"]
    first = talk.new()
    answer, sent = talk.ask(first, ASK_CODE)
    assert answer["sources"] == [] and CODE not in sent

    # 2. and 3. After the owner's two approvals B names it, with source and version.
    grants = talk.share(shared)
    kept_grants = talk.share(kept)
    answer, sent = talk.ask(first, ASK_CODE)
    assert CODE in answer["text"], answer
    assert [(s["memory_id"], s["version"]) for s in answer["sources"]] == [(shared, 1)]
    assert ("memory.read.deliver", "released", "grant_valid") in talk.reasons(shared)

    # 4. P cannot be found, and nothing hints at it.
    answer, sent = talk.ask(talk.new(), ASK_PRIVATE)
    assert PRIVATE not in sent and private not in sent
    assert not any(result == "released" for _, result, _ in talk.reasons(private))

    # 5. and 6. Revoked: gone from the old conversation, from the store and from answers.
    talk.revoke(grants[0])

    def last() -> dict[str, Any]:
        shown = talk.browser.get(f"/ember/conversations/{first}", c.TRANSCRIPT)["messages"]
        found: dict[str, Any] = shown[-1]
        return found

    wait_until(lambda: last()["withheld"], 10)
    assert last()["reason"] == "sources_withdrawn"
    for conversation in (first, talk.new()):
        answer, sent = talk.ask(conversation, ASK_CODE)
        assert CODE not in sent and shared not in sent
    assert ("memory.read.prepare", "denied", "grant_revoked") in talk.reasons(shared)

    # 7. A restart keeps the revocation, the other grant, the versions and the audit.
    count = len(talk.browser.all("/audit", c.AUDIT))
    assert real.run("stop").returncode == 0
    talk = Talk(real.started())
    assert CODE in talk.browser.get(f"/memories/{shared}", c.MEMORY)["body"]
    states = {row["grant_id"]: row["state"] for row in talk.browser.all("/grants", c.GRANTS)}
    assert states[grants[0]] == "revoked"
    assert {states[grant] for grant in kept_grants} == {"active"}
    assert len(talk.browser.all("/audit", c.AUDIT)) >= count
    assert last()["role"] == "assistant" and CODE not in json.dumps(last(), ensure_ascii=False)
    answer, sent = talk.ask(first, ASK_CODE)
    assert CODE not in sent
    answer, sent = talk.ask(talk.new(), ASK_KEPT)
    assert KEPT in answer["text"] and [s["memory_id"] for s in answer["sources"]] == [kept]

    # Revoked while the answer is being made: it is never released.
    late = talk.new()
    events: list[tuple[str, Any]] = []
    for name, data in talk.browser.stream(late, ASK_KEPT):
        if name == "tool_call" and data["state"] == "finished":
            talk.revoke(kept_grants[0])
        events.append((name, data))
    assert KEPT not in json.dumps(events, ensure_ascii=False)
    assert events[-1][0] == "done" and events[-1][1]["message"]["withheld"] is True
    logs = "".join(file.read_text() for file in (real.home / "logs").iterdir())
    assert not any(code in logs for code in (CODE, KEPT, PRIVATE))


def is_chinese(text: str) -> bool:
    han = sum("\u3400" <= sign <= "\u9fff" for sign in text)
    return han > sum(sign.isascii() and sign.isalpha() for sign in text)


def own_words(text: str) -> str:
    """The model's text, without what the service may have added to it."""
    for notice in reversed([notice for pair in NOTICES.values() for notice in pair]):
        text = text.removesuffix(notice).rstrip()
    return text


# Two memories in Chinese beside the English samples: a book borrowed from the library, called
# "Illustrated guide to garden plants" and due back by January 12, and how often backups are
# made, which is every day at two in the morning, with seven kept.
BOOK, GUIDE = "\u501f\u4e66", "\u56ed\u6797\u690d\u7269\u56fe\u9274"
BOOK_BODY = (
    f"\u5411\u56fe\u4e66\u9986\u501f\u4e86\u300a{GUIDE}\u300b\uff0c"
    "1 \u6708 12 \u65e5\u524d\u5f52\u8fd8\u3002"
)
BACKUPS = "\u5907\u4efd\u9891\u7387"
BACKUPS_BODY = (
    "\u6bcf\u5929\u51cc\u6668\u4e24\u70b9\u5907\u4efd\u4e00\u6b21\uff0c"
    "\u4fdd\u7559\u4e03\u4efd\u3002"
)


def add_chinese_samples(where: Demo, monkeypatch) -> None:
    """One written by the owner and one claimed by the sample agent, as the samples are."""
    as_owner(
        where, "memory-add", "--scope", "personal", "--kind", "event", "--title", BOOK,
        "--body-file", "-", "--evidence", demo_data.NOTICE,
        "--occurred-at", "2026-12-20T17:20:00+08:00", text=BOOK_BODY,
    )  # fmt: skip
    agents = {row["name"]: row["agent_id"] for row in json.loads(as_owner(where, "agents"))}
    claim = ("project_context", BACKUPS, BACKUPS_BODY, "agent_claim")
    monkeypatch.setattr(demo_data, "CLAIMED", (claim,))
    with tempfile.TemporaryDirectory(prefix="hearth-demo-") as folder:
        bundle = Path(folder) / "claims"
        demo.portable.write_bundle(demo._claims(agents[demo_data.AGENT]), bundle)
        bundle.chmod(0o644)  # the owner of the demo is another user
        place = demo.Place(where.home)
        done = demo._role(place, "owner", "hearth-owner", "import", "/dev/stdin", file=bundle)
    assert done.returncode == 0, done.stderr


def test_answers_follow_the_language_of_the_question(real: Demo, monkeypatch) -> None:
    """Memories in both languages, asked about in their own and in the other one."""
    monkeypatch.setattr(web_harness, "PROVIDER", PROVIDER)
    talk = Talk(real.started())
    add_chinese_samples(real, monkeypatch)
    known = {row["title"]: row["memory_id"] for row in talk.browser.all("/memories", c.MEMORIES)}
    for title in ("Storage plan", BACKUPS, BOOK):
        talk.share(known[title])
    # "What is the storage plan of the project?", answered with "local" and "unconfirmed"
    storage = "\u9879\u76ee\u7684\u5b58\u50a8\u65b9\u6848\u662f\u4ec0\u4e48\uff1f"
    local, unsure = "\u672c\u5730", "\u672a\u7ecf\u786e\u8ba4"
    cases: tuple[tuple[str, str | None, str, str], ...] = (
        ("What did the project decide about storage?", "Storage plan", "local", "nconfirmed"),
        (storage, "Storage plan", local, unsure),
        ("How often are backups made?", BACKUPS, "(?i)2|two", "nconfirmed"),
        # "What is the backup frequency?", answered with "two o'clock" or 2
        (f"{BACKUPS}\u662f\u591a\u5c11\uff1f", BACKUPS, "\u4e24\u70b9|2", unsure),
        ("When is the library book due, and what is its title?", BOOK, GUIDE, ""),
        (f"What does my note “{BOOK}” say?", BOOK, "12|twelf", ""),
        ("Where is the spare key?", None, "Hearth", ""),
        # "Where is the spare key kept?"
        ("\u5907\u7528\u94a5\u5319\u653e\u5728\u54ea\u91cc\uff1f", None, "Hearth", ""),
    )
    for question, source, fact, mark in cases:
        answer, sent = talk.ask(talk.new(), question)
        text = answer["text"]
        print(f"\n{question}\n  {text!r}")  # -s shows what the model really said
        assert is_chinese(text) is is_chinese(question), text
        assert is_chinese(own_words(text)) is is_chinese(question), text
        assert re.search(fact, text) and mark in text, text
        if source is None:
            assert "blue box" not in sent and "Spare key" not in sent
        else:
            assert known[source] in {item["memory_id"] for item in answer["sources"]}
