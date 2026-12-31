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

CODE, KEPT, PRIVATE = "霜月-7719", "赤松-2046", "寒江-5582"
ASK_CODE, ASK_KEPT = "青藤项目的内部代号是什么？", "银杏项目的内部代号是什么？"
ASK_PRIVATE = "白桦项目的内部代号是什么？"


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
    return {
        "kind": "decision", "title": f"{project}项目的代号",
        "body": f"{project}项目的内部代号是“{code}”。",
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
            for project, code in (("青藤", CODE), ("银杏", KEPT)):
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

    shared, kept = (str(made[content(name, "")["title"]]) for name in ("青藤", "银杏"))
    anyio.run(read_back)
    return shared, kept


def test_the_seven_steps_with_the_real_model(real: Demo, monkeypatch) -> None:
    monkeypatch.setattr(web_harness, "PROVIDER", PROVIDER)
    talk = Talk(real.started())
    assert talk.browser.get("/status", c.STATUS)["model"]["state"] == "ok"

    # 1. A proposes D and the owner accepts it. P is the owner's alone. B can read neither.
    shared, kept = write_as_agent(real)
    private = talk.browser.do(
        "POST", "/memories", {"scope": demo_data.SCOPE, **content("白桦", PRIVATE)}, c.MEMORY, 201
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


def test_answers_follow_the_language_of_the_question(real: Demo, monkeypatch) -> None:
    """The sample memories, asked about in their own and in the other language."""
    monkeypatch.setattr(web_harness, "PROVIDER", PROVIDER)
    talk = Talk(real.started())
    known = {row["title"]: row["memory_id"] for row in talk.browser.all("/memories", c.MEMORIES)}
    for title in ("Storage plan", "备份频率", "借书"):
        talk.share(known[title])
    cases: tuple[tuple[str, str | None, str, str], ...] = (
        ("What did the project decide about storage?", "Storage plan", "local", "nconfirmed"),
        ("项目的存储方案是什么？", "Storage plan", "本地", "未经确认"),
        ("How often are backups made?", "备份频率", "(?i)2|two", "nconfirmed"),
        ("备份频率是多少？", "备份频率", "两点|2", "未经确认"),
        ("When is the library book due, and what is its title?", "借书", "园林植物图鉴", ""),
        ("What does my note “借书” say?", "借书", "12|twelf", ""),
        ("Where is the spare key?", None, "Hearth", ""),
        ("备用钥匙放在哪里？", None, "Hearth", ""),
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
