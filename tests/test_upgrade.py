"""An existing installation after the upgrade that asks for every approval once more.

The databases were made by the version before; see ``baseline/make.py``.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from hearth import storage
from hearth.client import CoreClient
from hearth.storage import Database
from tests.baseline_site import IDS, OldSite, load
from tests.conftest import error_code
from tests.ember_site import ANSWER, FIELDS, PROVIDER, PURPOSE, search
from tests.harness import SRC, stored, table

READ = {"memory_id": IDS["memories"]["claim"], "version": 1, "purpose": IDS["purpose"]}
OLD = {"withheld": True, "reason": "made_before_upgrade"}
WITHDRAWN = {"withheld": True, "reason": "sources_withdrawn"}
MISSING = "mem_" + "0" * 32


@pytest.fixture
def site(tmp_path: Path) -> OldSite:
    return OldSite(tmp_path)


def approve(site: OldSite, agent: str, *parties: str, **changes: Any) -> list[str]:
    made = []
    for party in parties:
        action = "disclose" if party.startswith("provider:") else "read"
        terms = {
            **READ, "agent_id": IDS["agents"][agent], "fields": ["title", "body"],
            "action": action, "recipient": party, "duration_seconds": 3600, **changes,
        }  # fmt: skip
        shown = site.owner.call("grant_preview", terms)
        body = {name: shown[name] for name in ("proposal", "digest")}
        made.append(str(site.owner.call("grant_approve", body)["grant_id"]))
    return made


def own(agent: str) -> str:
    return f"agent:{IDS['agents'][agent]}"


def gets(client: CoreClient) -> dict[str, Any]:
    """What each call that can return content gives this agent."""
    purpose = {"purpose": IDS["purpose"]}
    calls = {
        "memory_get": READ,
        "memory_get named": {**READ, "fields": ["body"]},
        "memory_disclose": {**READ, "fields": ["body"], "recipient": "provider:x"},
        "memory_search": {**purpose, "query": "storage"},
        "memory_search part": {**purpose, "query": "storage nothing", "match": "any"},
        "memory_list": purpose,
    }
    found = {}
    for name, params in calls.items():
        try:
            answer = client.call(name.split()[0], params)
        except Exception as error:  # noqa: BLE001
            found[name] = getattr(error, "code", repr(error))
        else:
            found[name] = answer.get("items", answer.get("fields"))
    return found


NOTHING = {
    "memory_get": "not_found", "memory_get named": "not_found", "memory_disclose": "not_found",
    "memory_search": [], "memory_search part": [], "memory_list": [],
}  # fmt: skip


# -- the core -------------------------------------------------------------------------------


def test_every_old_approval_ends_once_and_no_row_is_lost(tmp_path: Path) -> None:
    path = tmp_path / "hearth.db"
    load("core.sql", path)
    before, audit = stored(path), table(path, "audit_events")
    assert Database(path).migrate() == 1
    after = stored(path)
    for name, rows in before.items():
        assert len(after[name]) == len(rows), name
        for old, new in zip(rows, after[name], strict=True):
            assert {key: new[key] for key in old} == old
    assert [{key: new[key] for key in old} for old, new in
            zip(audit, table(path, "audit_events"), strict=True)] == audit  # fmt: skip
    assert {row["declaration"] for row in after["grants"] + after["access_requests"]} == {-1}
    assert [row["name"] for row in after["agents"] if row["told_of_upgrade"]] == ["ember"]
    assert Database(path).migrate() == 0 and stored(path) == after


def test_nobody_reads_until_both_are_approved_again(site: OldSite) -> None:
    for name in ("both", "changed", "approved-later", "reads-only"):
        assert gets(site.agent_named(name)) == NOTHING, name
        assert gets(site.agent_named(name)) == NOTHING, name  # a new session
    provider = {name: "provider:x" for name in ("both", "changed")}
    provider["approved-later"] = "provider:y"
    rows = [row for row in site.owner.call("grant_list", {})["items"] if row["state"] == "active"]
    assert len(rows) > 10
    for row in rows:
        assert (row["ended_by"], row["gives_access"]) == ("upgrade", False)
        assert "approve_again" in row["still_needed"]

    # An old one never pairs with a new one, whichever comes first.
    first = {"both": own("both"), "changed": "provider:x", "approved-later": "provider:y"}
    second = {"both": "provider:x", "changed": own("changed"),
              "approved-later": own("approved-later")}  # fmt: skip
    for name in first:
        approve(site, name, first[name])
        assert gets(site.agent_named(name)) == NOTHING, name
    for name in second:
        approve(site, name, second[name])
        assert gets(site.agent_named(name))["memory_get"]["body"] == site.BODY, name

    for _ in range(2):  # later starts end nothing
        site.core.stop()
        assert Database(site.db).migrate() == 0
        site.core.start()
        for name in second:
            assert gets(site.agent_named(name))["memory_get"]["body"] == site.BODY, name


def test_the_audit_tells_the_owner_why(site: OldSite) -> None:
    assert error_code(site.agent_named("both").call, "memory_get", READ) == "not_found"
    assert site.audit()[-1]["reason"] == "approval_ended_by_upgrade"
    assert error_code(site.agent_named("reads-only").call, "memory_get", READ) == "not_found"
    assert site.audit()[-1]["reason"] == "recipient_not_declared"


def test_old_previews_and_requests_cannot_be_approved(site: OldSite) -> None:
    grants, requests = table(site.db, "grants"), table(site.db, "access_requests")
    (row,) = site.owner.call("request_list", {})["items"]
    assert (row["access_request_id"], row["cannot_approve"]) == (IDS["request"], "upgrade")
    ask = {"access_request_id": IDS["request"]}
    assert error_code(site.owner.call, "request_preview", ask) == "request_outdated"
    codes = []
    for preview in IDS["previews"]:
        old = preview["proposal"]
        # Its times are still to come, and its digest is the one that version made for them.
        proposal = {**old, "expires_at": requests[0]["created_at"].replace("20", "21", 1)}
        content = [proposal, preview["agent_name"], preview["scope"], preview["current_version"],
                   preview["content"], preview["recipient_chain"]]  # fmt: skip
        digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
        for body in (preview["digest"], digest):
            codes.append(
                error_code(site.owner.call, "grant_approve", {"proposal": proposal, "digest": body})
            )
    assert codes == ["conflict"] * 6
    exact = IDS["previews"][2]
    body = {name: exact[name] for name in ("proposal", "digest")}
    assert error_code(site.owner.call, "grant_approve", body) == "request_outdated"
    assert table(site.db, "grants") == grants
    assert table(site.db, "access_requests") == requests
    site.owner.call("request_deny", ask)
    assert site.owner.call("request_list", {})["items"] == []


def test_a_proposal_shows_which_older_grants_still_share(site: OldSite) -> None:
    agent = IDS["agents"]["both"]
    approve(site, "both", own("both"), "provider:x")
    site.owner.call("agent_proposing", {"agent_id": agent, "scope": site.SCOPE, "allowed": True})
    new = {"memory_id": READ["memory_id"], "base_version": 1, "purpose": READ["purpose"],
           "kind": "decision", "title": "t", "body": "b"}  # fmt: skip
    site.agent_named("both").call("memory_propose_update", new)

    def shown() -> dict[str, Any]:
        (row,) = site.owner.call("proposal_list", {})["items"]
        return site.owner.call("proposal_get", {"proposal_id": row["proposal_id"]})

    def access() -> dict[str, bool]:
        return {row["grant_id"]: row["gives_access"] for row in shown()["older_grants"]}

    def listed() -> dict[str, bool]:
        return {row["grant_id"]: row["gives_access"]
                for row in site.owner.call("grant_list", {})["items"]}  # fmt: skip

    before = access()
    assert set(before.values()) == {True, False} and before.items() <= listed().items()
    assert [before[grant] for grant in IDS["both_grants"]] == [False, False]
    # When the other approval ends, what was shown is no longer true, so it binds nobody.
    old, giving = shown(), [grant for grant, gives in before.items() if gives]
    site.revoke(giving[:1])
    assert access()[giving[1]] is False and access().items() <= listed().items()
    decide = {"proposal_id": old["proposal_id"], "digest": old["digest"],
              "revoke_older_grants": False}  # fmt: skip
    assert error_code(site.owner.call, "proposal_approve", decide) == "conflict"


def test_an_outside_agent_cannot_tell_ended_from_missing(site: OldSite) -> None:
    for name in ("both", "reads-only"):
        client = site.raw("agent", f"sample-{name}")
        replies: list[Any] = []
        for memory in (READ["memory_id"], IDS["memories"]["private"], MISSING):
            for extra in ({}, {"fields": ["body"]}):
                client.send(
                    {"id": "1", "method": "memory_get",
                     "params": {**READ, "memory_id": memory, **extra}}, 5
                )  # fmt: skip
                reply = client.receive(5)
                reply["error"].pop("request_id", None)
                replies.append({**reply, "request_id": None})
        assert replies == [replies[0]] * 6 and replies[0]["error"]["code"] == "not_found"


def test_old_write_scopes_give_nothing(site: OldSite) -> None:
    client = site.agent_named("reads-only")
    before = {name: table(site.db, name) for name in ("memories", "memory_versions", "proposals")}
    answers = set()
    text = {"kind": "fact", "title": "t", "body": "b"}
    for method, params in (
        ("memory_add", {"scope": site.SCOPE, **text}),
        ("memory_add", {"scope": "unknown", **text}),
        ("memory_update", {"memory_id": READ["memory_id"], "expected_version": 1, **text}),
        ("memory_update", {"memory_id": MISSING, "expected_version": 9, **text}),
        ("memory_update", {}),
    ):
        with pytest.raises(Exception) as caught:
            client.call(method, params)
        answers.add((caught.value.code, str(caught.value)))  # type: ignore[attr-defined]
    assert len(answers) == 1 and answers.pop()[0] == "propose_instead"
    assert error_code(client.call, "memory_propose", {"scope": site.SCOPE, **text}) == "forbidden"
    ask = {**READ, "fields": ["body"]}
    for memory in (READ["memory_id"], MISSING):
        assert error_code(client.call, "access_request", {**ask, "memory_id": memory}) == (
            "forbidden"
        )
    assert {name: table(site.db, name) for name in before} == before
    agents = {row["name"]: row for row in site.owner.call("agent_list", {})["items"]}
    old = agents["reads-only"]
    assert (old["former_write_scopes"], old["propose_scopes"]) == ([site.SCOPE], [])
    assert not any(row["may_request_access"] for row in agents.values())


def test_an_interrupted_upgrade_leaves_the_old_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "hearth.db"
    load("core.sql", path)
    before = stored(path)
    broken = [(number, script + "\nINSERT INTO nowhere VALUES (1);" if number == 3 else script)
              for number, script in storage._migrations()]  # fmt: skip
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_migrations", lambda: broken)
        with pytest.raises(sqlite3.Error):
            Database(path).migrate()
    assert stored(path) == before

    # The same when the process dies after the last statement and before the commit.
    code = (
        "import os, signal, sys\nfrom hearth import storage\n"
        "old = storage._statements\n"
        "def statements(script):\n"
        "    yield from old(script)\n"
        "    os.kill(os.getpid(), signal.SIGKILL)\n"
        "storage._statements = statements\n"
        "storage.Database(sys.argv[1]).migrate()\n"
    )
    done = subprocess.run([sys.executable, "-c", code, str(path)],
                          env={"PATH": os.environ["PATH"], "PYTHONPATH": SRC})  # fmt: skip
    assert done.returncode == -signal.SIGKILL
    assert stored(path) == before
    assert Database(path).migrate() == 1
    assert {row["declaration"] for row in stored(path)["grants"]} == {-1}


# -- Ember's chats --------------------------------------------------------------------------


def last(site: OldSite, chat: str) -> dict[str, Any]:
    message = site.messages(site.chats[chat])[1]
    return {name: message.get(name) for name in ("withheld", "reason")} if (
        message["withheld"]) else message  # fmt: skip


def renew(site: OldSite, keys: str, *actions: str, version: int = 1) -> list[str]:
    return [grant for key in keys
            for grant in site.allow(site.ids[key], *actions, version=version)]  # fmt: skip


def kept(site: OldSite, *chats: str) -> None:
    for chat in chats:
        text, erased = site.stored()[chat]
        assert text.startswith(f"ANSWER_{chat}") and not erased, chat


def erased(site: OldSite, *chats: str) -> None:
    for chat in chats:
        assert site.stored()[chat] == ("", True), chat
        assert f"ANSWER_{chat}".encode() not in site.bytes_on_disk()


def test_old_answers_stay_hidden_and_on_disk(site: OldSite) -> None:
    site.open()
    for _ in range(2):
        shown = last(site, "plain")
        assert (shown["withheld"], shown["text"]) == (False, "ANSWER_plain")
        for chat in ("single", "pair"):
            assert last(site, chat) == OLD
            question = site.messages(site.chats[chat])[0]
            assert question["text"] == f"USER_{chat}"
        assert last(site, "erased") == WITHDRAWN
        kept(site, "plain", "single", "pair")
        site.ember.recheck()  # the gateway asks for this after every change
        kept(site, "plain", "single", "pair")
        erased(site, "erased", "mixed_last", "mixed_first")
        site.reopen()


@pytest.mark.parametrize("chat", ["mixed_last", "mixed_first"])
def test_a_source_withdrawn_before_the_upgrade_erases_at_the_first_look(
    site: OldSite, chat: str
) -> None:
    assert site.stored()[chat][0].startswith("ANSWER_")
    renew(site, "M")  # the other source holds
    site.open()
    assert last(site, chat) == WITHDRAWN
    erased(site, "mixed_last", "mixed_first")
    kept(site, "single", "pair")


@pytest.mark.parametrize(
    ("keys", "actions"),
    [("SPQ", ["read"]), ("SPQ", ["disclose"]), ("P", []), ("Q", []), ("SPQ", [])],
)
def test_new_approvals_bring_no_old_answer_back(
    site: OldSite, keys: str, actions: list[str]
) -> None:
    made = renew(site, keys, *actions)  # before anybody looks
    site.open()
    for _ in range(2):
        assert last(site, "single") == last(site, "pair") == OLD
        site.ember.recheck()
        kept(site, "single", "pair")
        site.reopen()
    if not actions:
        site.revoke(made)
        assert last(site, "pair") == WITHDRAWN
        erased(site, "pair")


@pytest.mark.parametrize("which", [0, 1])
def test_withdrawing_an_ended_approval_erases(site: OldSite, which: int) -> None:
    site.open()
    grant = IDS["ember_grants"]["Q"][which]
    site.revoke([grant])
    row = site.audit()[-1]
    assert (row["action"], row["grant_id"], row["result"], row["reason"]) == (
        "grant.revoke", grant, "allowed", "revoked_by_owner",
    )  # fmt: skip
    site.ember.recheck()
    assert last(site, "pair") == WITHDRAWN and last(site, "single") == OLD
    erased(site, "pair")
    kept(site, "single")


def test_expiry_deletion_and_a_new_provider_erase(site: OldSite) -> None:
    site.open()
    conn = sqlite3.connect(site.db)  # time cannot be moved in a running core
    (trigger,) = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'grants_binding_immutable'"
    ).fetchone()
    conn.execute("DROP TRIGGER grants_binding_immutable")
    conn.execute("UPDATE grants SET expires_at = not_before WHERE grant_id = ?",
                 (IDS["ember_grants"]["S"][1],))  # fmt: skip
    conn.execute(trigger)
    conn.commit()
    conn.close()
    assert last(site, "single") == WITHDRAWN and last(site, "pair") == OLD
    site.owner.call("memory_delete", {"memory_id": site.ids["P"]})
    assert last(site, "pair") == WITHDRAWN
    erased(site, "single", "pair")


def test_another_provider_after_the_upgrade_erases(site: OldSite) -> None:
    site.open()
    assert last(site, "single") == OLD
    for provider in ("provider:x", PROVIDER):
        site.owner.call("agent_provider", {"agent_id": site.ember_id, "model_provider": provider})
    assert last(site, "single") == last(site, "pair") == WITHDRAWN
    erased(site, "single", "pair")


@pytest.mark.parametrize("steps", [["none"], ["unknown"], ["none", "unknown", "none"]])
def test_the_first_recipient_after_the_upgrade_erases_nothing(
    tmp_path: Path, steps: list[str]
) -> None:
    """The upgrade makes the owner name one, so that alone is no withdrawal."""
    site = OldSite(tmp_path, ember_provider=steps[0])
    site.open()

    def name(provider: str) -> None:
        site.owner.call("agent_provider", {"agent_id": site.ember_id, "model_provider": provider})

    site.ember.recheck()
    kept(site, "single", "pair", "renewed", "twice")
    erased(site, "mixed_last", "mixed_first")  # withdrawn before, whoever the recipient is
    for provider in (*steps[1:], PROVIDER, PROVIDER):
        name(provider)
        site.ember.recheck()
        assert last(site, "single") == last(site, "pair") == OLD
        site.reopen()
    kept(site, "single", "pair", "renewed", "twice")
    made = renew(site, "PST")
    for chat in ("single", "pair"):
        assert site.say(site.chats[chat], "NEXT", "A fixed reply.")[-1][0] == "done"
        assert not any(word in site.model.prompts[-1] for word in ("ANSWER_", "TITLE_", "SRC_"))
    kept(site, "single", "pair", "renewed", "twice")
    # Withdrawals count as always: of an old approval, and of a new one.
    site.revoke(IDS["ember_grants"]["S"][:1])
    site.revoke(made[1:2])  # to disclose P
    site.ember.recheck()
    erased(site, "single", "pair")
    kept(site, "renewed", "twice")
    # Another recipient is a decision, and going back does not undo it.
    for provider in ("provider:x", PROVIDER):
        name(provider)
    site.ember.recheck()
    erased(site, "renewed", "twice")


@pytest.mark.parametrize("between", ["none", "unknown"])
def test_taking_the_recipient_away_erases(site: OldSite, between: str) -> None:
    site.open()
    for provider in (between, PROVIDER):
        site.owner.call("agent_provider", {"agent_id": site.ember_id, "model_provider": provider})
    site.ember.recheck()
    erased(site, "single", "pair", "renewed", "twice")


def test_nothing_hidden_reaches_the_model(site: OldSite) -> None:
    site.open()
    for chat in ("single", "pair", "mixed_last"):
        events = site.say(site.chats[chat], "NEXT", "A fixed reply.")
        assert events[-1][1]["message"]["text"] == "A fixed reply."
        seen = site.model.prompts[-1]
        assert "NEXT" in seen
        assert not any(word in seen for word in ("ANSWER_", "TITLE_", "SRC_"))
    assert site.model.log[0] == "forget"  # nor through a cache from before
    kept(site, "single", "pair")

    # With a new approval the same chat works, and only the new answer is used afterwards.
    made = renew(site, "S")
    look = [lambda _: [search("LOOKUPS")], ANSWER]
    message = site.say(site.chats["single"], "AGAIN", *look)[-1][1]["message"]
    assert message["text"] == ANSWER and message["sources"][0]["title"] == "TITLE_S"
    assert "SRC_S" in site.model.prompts[-1] and "ANSWER_" not in site.model.prompts[-1]
    site.reopen()  # which marks nothing new
    assert last(site, "single") == OLD
    assert site.messages(site.chats["single"])[-1]["text"] == ANSWER
    site.say(site.chats["single"], "MORE", "Another reply.")
    assert ANSWER in site.model.prompts[-1] and "ANSWER_" not in site.model.prompts[-1]
    kept(site, "single")
    site.revoke(made)
    shown = site.messages(site.chats["single"])
    assert shown[1]["reason"] == shown[5]["reason"] == "sources_withdrawn"
    erased(site, "single")


def test_a_newer_version_erases_no_old_answer(site: OldSite) -> None:
    text = {"kind": "decision", "title": "TITLE_S", "body": "LOOKUPS SRC_S new"}
    change = {"memory_id": site.ids["S"], "expected_version": 1, **text}
    site.owner.call("memory_update", change)
    site.open()
    renew(site, "S")
    renew(site, "S", version=2)
    site.say(site.chats["single"], "NEXT", "A fixed reply.")
    assert last(site, "single") == OLD
    kept(site, "single")
    assert "ANSWER_" not in site.model.prompts[-1]


def new_answer(site: OldSite, chat: str, key: str, text: str) -> None:
    message = site.say(chat, "ASK", lambda _: [search(f"LOOKUP{key}")], text)[-1][1]["message"]
    assert message["text"] == text and message["sources"][0]["title"] == f"TITLE_{key}"


@pytest.mark.parametrize("first", ["look", "recheck", "question"])
@pytest.mark.parametrize("chat", ["mixed_last", "mixed_first"])
def test_new_approvals_hide_no_earlier_withdrawal(site: OldSite, chat: str, first: str) -> None:
    renew(site, "SPQRMNTU")  # all of them, before Ember's first look
    site.open()
    if first == "look":
        assert last(site, chat) == WITHDRAWN
    elif first == "recheck":
        site.ember.recheck()
    else:
        assert site.say(site.chats[chat], "NEXT", "A fixed reply.")[-1][0] == "done"
        assert "NEXT" in site.model.prompts[-1]
    assert not any(word in str(site.model.prompts) for word in ("ANSWER_", "TITLE_", "SRC_"))
    for _ in range(2):
        erased(site, "mixed_last", "mixed_first", "erased")
        kept(site, "plain", "single", "pair", "renewed", "twice")
        assert last(site, "mixed_last") == last(site, "mixed_first") == WITHDRAWN
        assert last(site, "single") == last(site, "renewed") == last(site, "twice") == OLD
        site.reopen()
        site.ember.recheck()


def test_a_restart_before_the_first_look_changes_nothing(site: OldSite) -> None:
    renew(site, "MN")
    site.open()  # marks the answers, and nobody asks for them
    kept(site, "mixed_last", "mixed_first")
    site.core.stop()
    site.core.start()
    site.reopen()
    site.ember.recheck()
    erased(site, "mixed_last", "mixed_first")
    kept(site, "single", "pair", "renewed", "twice")


def test_an_equivalent_old_approval_keeps_the_text(site: OldSite) -> None:
    site.open()
    site.revoke(IDS["ember_grants"]["U"])
    renew(site, "U", "read")
    site.ember.recheck()
    assert last(site, "twice") == OLD
    kept(site, "twice", "renewed")
    site.revoke(IDS["ember_again"]["U"][:1])
    renew(site, "U")
    assert last(site, "twice") == WITHDRAWN
    erased(site, "twice")
    kept(site, "renewed")


def test_only_the_end_of_a_used_approval_erases(site: OldSite) -> None:
    site.open()
    ids, both = site.ids, IDS["agents"]["both"]
    text = {"kind": "decision", "title": "TITLE_S", "body": "LOOKUPS SRC_S new"}
    site.owner.call("memory_update", {"memory_id": ids["S"], "expected_version": 1, **text})
    site.owner.call("provider_add", {"recipient": "provider:other"})
    site.owner.call("purpose_add", {"purpose": "another purpose"})
    s = ids["S"]
    for grants in (
        renew(site, "T"),  # another memory
        renew(site, "S", version=2),
        site.allow(s, purpose="another purpose"),
        site.allow(s, fields=["evidence"]),  # which no answer used
        site.allow(s, "disclose", recipient="provider:other"),
        [site.grant_one(agent_id=both, memory_id=s, version=1, fields=["body"], purpose=PURPOSE,
                        action="read", recipient=f"agent:{both}")],
    ):  # fmt: skip
        site.revoke(grants)
        site.ember.recheck()
        kept(site, "single", "pair", "twice")
    # One of two new approvals that say the same is no end either, but the second is,
    # and what is approved afterwards does not undo it.
    first, second = renew(site, "S"), renew(site, "S")
    site.revoke(first)
    site.ember.recheck()
    kept(site, "single")
    site.revoke(second)
    renew(site, "S")
    site.ember.recheck()
    erased(site, "single")
    kept(site, "pair", "twice")
    assert last(site, "twice") == OLD


def test_new_answers_follow_the_new_approvals_only(site: OldSite) -> None:
    made = renew(site, "N")
    site.open()
    other = site.conversation()
    new_answer(site, other, "N", "FRESH one")
    new_answer(site, site.chats["mixed_last"], "N", "FRESH two")
    site.reopen()
    for _ in range(2):
        site.ember.recheck()
        assert site.messages(other)[1]["text"] == "FRESH one"
        shown = site.messages(site.chats["mixed_last"])
        assert (shown[1]["reason"], shown[3]["text"]) == ("sources_withdrawn", "FRESH two")
    # Withdrawing an old approval again says nothing about them either.
    fresh = renew(site, "Q")
    third = site.conversation()
    new_answer(site, third, "Q", "FRESH three")
    site.revoke(IDS["ember_grants"]["Q"])
    site.ember.recheck()
    erased(site, "pair")
    assert site.messages(third)[1]["text"] == "FRESH three"
    site.revoke(made + fresh)
    assert site.messages(other)[1]["withheld"] and site.messages(third)[1]["withheld"]
    assert b"FRESH" not in site.bytes_on_disk()


def test_only_ember_is_told_what_the_upgrade_ended(site: OldSite) -> None:
    ask = {**READ, "fields": ["title", "body"], "before_upgrade": True}
    approve(site, "both", own("both"), "provider:x")
    for name in ("both", "changed", "reads-only"):
        for memory in (READ["memory_id"], site.ids["S"], MISSING):
            code = error_code(site.agent_named(name).call, "memory_get",
                              {**ask, "memory_id": memory})  # fmt: skip
            assert code == "not_found", (name, memory)
    ember = site.agent_named("ember")
    renew(site, "SN")
    for key, code in {"S": "approval_ended", "N": "not_found", "M": "approval_ended"}.items():
        used = {"memory_id": site.ids[key], "version": 1, "fields": FIELDS, "purpose": PURPOSE,
                "before_upgrade": True}  # fmt: skip
        assert error_code(ember.call, "memory_get", used) == code, key
        del used["fields"]
        assert error_code(ember.call, "memory_get", used) == "invalid_request"


def test_the_mark_is_set_in_one_step(tmp_path: Path) -> None:
    site = OldSite(tmp_path)
    conn = sqlite3.connect(site.state / "ember.db")
    assert "old" not in [row[1] for row in conn.execute("PRAGMA table_info(messages)")]
    conn.close()
    site.open()
    site.store.close()
    conn = sqlite3.connect(site.state / "ember.db")
    rows = conn.execute("SELECT old, EXISTS (SELECT 1 FROM sources s WHERE s.message_id ="
                        " m.message_id) FROM messages m").fetchall()  # fmt: skip
    conn.close()
    assert len(rows) == 16 and all(old == depends for old, depends in rows)
    assert {old for old, _ in rows} == {0, 1}
    assert PURPOSE == IDS["ember_purpose"] and FIELDS == IDS["ember_fields"]
