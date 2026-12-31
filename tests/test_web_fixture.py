"""The front end's development fixture keeps to the contract and says what it is."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests import web_contract as c
from tools import web_fixture as fixture

MEMORY = fixture.fixed_id("mem", 1)


def serve(tmp_path: Path, *arguments: str) -> tuple[fixture.ThreadingHTTPServer, c.Browser]:
    (tmp_path / "index.html").write_text("<!doctype html><title>x</title>")
    (tmp_path / ".hidden.js").write_text("")
    server = fixture.make_server(["--web", str(tmp_path), "--port", "0", *arguments])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, c.Browser(server.server_address[1])


@pytest.fixture
def browser(tmp_path: Path) -> Iterator[c.Browser]:
    server, browser = serve(tmp_path)
    assert browser.login(fixture.LOGIN_CODE).status == 200
    yield browser
    server.shutdown()
    server.server_close()


def test_every_response_is_marked_as_a_fixture(browser: c.Browser) -> None:
    assert browser.get("/session", c.SESSION)["dev_fixture"] is True
    assert browser.get("/status", c.STATUS)["dev_fixture"] is True
    for path in ("/", "/api/v1/status", "/api/v1/nothing"):
        assert browser.send("GET", path).headers["x-hearth-fixture"] == "1"


def test_static_files_and_session_rules(browser: c.Browser) -> None:
    page = browser.send("GET", "/")
    assert page.status == 200 and "'none'" in page.headers["content-security-policy"]
    assert browser.send("GET", "/.hidden.js").code == "not_found"
    assert browser.refused("POST", "/scopes") == "method_not_allowed"
    c.check_two_secrets(browser, lambda: fixture.LOGIN_CODE)
    assert browser.refused("GET", "/scopes?colour=red") == "invalid_request"
    assert browser.refused("GET", "/scopes", Host="evil.example") == "host_rejected"
    assert browser.refused("GET", "/scopes", Cookie=None) == "unauthenticated"
    assert browser.refused("DELETE", "/grants", Origin="http://evil.example") == "origin_rejected"
    assert browser.send("DELETE", "/api/v1/session").status == 204
    assert browser.refused("GET", "/scopes") == "unauthenticated"


def test_reading_keeps_to_the_schemas(browser: c.Browser) -> None:
    memories = browser.all("/memories?limit=20", c.MEMORIES)
    assert len(memories) == 64 == len({row["memory_id"] for row in memories})
    assert {row["status"] for row in memories} == set(c.STATUSES)
    for path, schema in (
        (f"/memories/{MEMORY}", c.MEMORY),
        (f"/memories/{MEMORY}/versions", c.VERSIONS),
        ("/scopes", c.SCOPES),
        ("/agents", c.AGENTS),
        ("/audit?actor=agent", c.AUDIT),
        ("/ember/conversations", c.CONVERSATIONS),
    ):
        assert browser.get(path, schema)
    states = {row["effective_state"] for row in browser.all("/grants", c.GRANTS)}
    assert states == {"active", "expired", "revoked", "imported_inactive"}
    conversation = browser.all("/ember/conversations", c.CONVERSATIONS)[0]["conversation_id"]
    messages = browser.get(f"/ember/conversations/{conversation}", c.TRANSCRIPT)["messages"]
    assert any(message["withheld"] for message in messages)


def test_editing_and_deciding(browser: c.Browser) -> None:
    path = f"/memories/{MEMORY}"
    edited = browser.do("PATCH", path, {"expected_version": 1, "title": "New title"}, c.MEMORY)
    assert (edited["version"], edited["status"]) == (2, "user_confirmed")
    assert browser.refused("PATCH", path, {"expected_version": 1, "title": "Old"}) == (
        "version_conflict"
    )
    assert browser.do("POST", f"{path}/dispute", {"version": 1}, c.MEMORY)["status"] == "disputed"
    assert browser.do("POST", f"{path}/confirm", {"version": 2}, c.MEMORY)
    new = {"scope": "project:demo", "kind": "fact", "title": "Title", "body": "Text"}
    made = browser.do("POST", "/memories", new, c.MEMORY, 201)
    assert browser.send("DELETE", f"/api/v1/memories/{made['memory_id']}").status == 204

    waiting = browser.all("/grant-requests", c.REQUESTS)
    for row in waiting:
        shown = browser.get(f"/grant-requests/{row['access_request_id']}", c.REQUEST)
        where = f"/grant-requests/{row['access_request_id']}"
        if shown["cannot_approve"]:
            old = {"proposal": {"access_request_id": row["access_request_id"]}, "digest": "0"}
            assert browser.refused("POST", f"{where}/approve", old) == "request_outdated"
        if shown["preview"] is None:
            browser.do("POST", f"{where}/deny", {}, c.DENIED)
        else:
            body = {name: shown["preview"][name] for name in ("proposal", "digest")}
            assert browser.refused("POST", f"{where}/approve", {**body, "digest": "0"}) == (
                "conflict"
            )
            grant = browser.do("POST", f"{where}/approve", body, c.APPROVED)
            revoke = f"/grants/{grant['grant_id']}/revoke"
            assert browser.do("POST", revoke, {}, c.GRANT)["state"] == "revoked"
    assert [row["cannot_approve"] for row in waiting] == [None, None, None, "upgrade"]
    assert browser.all("/grant-requests", c.REQUESTS) == []


def test_proposals_and_agents(browser: c.Browser) -> None:
    rows = browser.all("/proposals?limit=3", c.PROPOSALS)
    waiting = [row for row in rows if row["state"] == "pending"]
    assert {row["state"] for row in rows} == {"pending", "approved", "rejected"}
    assert {kind for row in waiting for kind in row["conflicts"]} == set(c.CONFLICTS)
    kinds = set()
    for row in rows:
        path = f"/proposals/{row['proposal_id']}"
        shown = browser.get(path, c.PROPOSAL)
        assert sorted({item["type"] for item in shown["conflicts"]}) == row["conflicts"]
        listed = {row["grant_id"]: row["gives_access"] for row in browser.all("/grants", c.GRANTS)}
        for grant in shown["older_grants"]:
            assert grant["gives_access"] == listed[grant["grant_id"]]
            kinds.add(grant["gives_access"])
        decide = {"digest": shown["digest"], "revoke_older_grants": True}
        if row["state"] != "pending":
            assert browser.refused("POST", f"{path}/approve", decide) == "already_decided"
    assert kinds == {True, False}
    first, other, *_ = (row for row in waiting if row["target_memory_id"])
    path, stale = f"/proposals/{first['proposal_id']}", f"/proposals/{other['proposal_id']}"
    before = browser.get(stale, c.PROPOSAL)["digest"]
    decide = {"digest": browser.get(path, c.PROPOSAL)["digest"], "revoke_older_grants": False}
    fixed = {**decide, "correction": {"title": "Handover"}}
    saved = browser.do("POST", f"{path}/approve", fixed, c.SAVED)
    made = browser.get(f"/memories/{saved['memory_id']}", c.MEMORY)
    assert made["origin"]["corrected"] is True and made["author"]["kind"] == "owner"
    late = {"digest": before, "revoke_older_grants": False}
    assert browser.refused("POST", f"{stale}/approve", late) == "conflict"
    browser.do("POST", f"{stale}/reject", {}, c.REJECTED)
    assert browser.send("DELETE", f"/api/v1{stale}").status == 204
    same = next(row for row in waiting if row["conflicts"] == ["same_title"])
    path = f"/proposals/{same['proposal_id']}"
    shown = browser.get(path, c.PROPOSAL)
    decide = {
        "digest": shown["digest"], "revoke_older_grants": True, "replaces_memory_id": MEMORY,
    }  # fmt: skip
    saved = browser.do("POST", f"{path}/approve", decide, c.SAVED)
    assert (saved["memory_id"], saved["version"]) == (MEMORY, 2) and saved["revoked_grants"]

    agents = {row["name"]: row for row in browser.all("/agents", c.AGENTS)}
    path = f"/agents/{agents['editor']['agent_id']}"
    change = {"scope": "personal", "allowed": True}
    assert "personal" in browser.do("POST", f"{path}/proposing", change, c.AGENT)["propose_scopes"]
    allowed = {"allowed": True}
    assert browser.do("POST", f"{path}/requesting", allowed, c.AGENT)["may_request_access"]
    assert browser.do("POST", f"{path}/disable", {}, c.AGENT)["status"] == "disabled"
    terms = {
        "agent_id": agents["agent-a"]["agent_id"], "memory_id": MEMORY, "version": 1,
        "fields": ["title"], "purpose": fixture.SHARED, "action": "read", "duration_seconds": 60,
    }  # fmt: skip
    assert browser.refused("POST", "/grants/preview", terms) == "recipient_not_declared"


def test_owner_shares_a_memory_with_ember(browser: c.Browser) -> None:
    ember = next(a for a in browser.all("/agents", c.AGENTS) if a["is_ember"])
    terms = {
        "agent_id": ember["agent_id"], "memory_id": fixture.fixed_id("mem", 3), "version": 1,
        "fields": ["title", "body"], "purpose": ember["purpose"], "duration_seconds": 3600,
    }  # fmt: skip
    disclose = {"action": "disclose", "recipient": ember["model_provider"]}
    for extra in ({"action": "read"}, disclose):
        shown = browser.do("POST", "/grants/preview", {**terms, **extra}, c.PREVIEW)
        body = {name: shown[name] for name in ("proposal", "digest")}
        browser.do("POST", "/grants", body, c.APPROVED, 201)
    assert browser.refused("POST", "/grants/preview", {**terms, "action": "disclose"}) == (
        "invalid_request"
    )
    other = {**terms, "action": "read", "purpose": "other"}
    assert browser.refused("POST", "/grants/preview", other) == "not_found"


def test_chat_events_are_marked_and_end_once(browser: c.Browser) -> None:
    conversation = browser.do("POST", "/ember/conversations", {}, c.CONVERSATION, 201)
    known = conversation["conversation_id"]
    events = list(browser.stream(known, "Hello"))
    assert [name for name, _ in events].count("done") == 1 and events[-1][0] == "done"
    assert events[-1][1]["message"]["text"].startswith(fixture.MARK)
    # As Ember does it: held back as a whole, and the sources come right before the end.
    names = [name for name, _ in events]
    assert "delta" not in names and names[-2] == "sources"
    assert events[-2][1]["sources"] == events[-1][1]["message"]["sources"] != []
    free = [name for name, _ in browser.stream(known, "/denied")]
    assert "delta" in free and "sources" not in free
    assert "sources" not in [name for name, _ in browser.stream(known, "/withheld")]
    assert list(browser.stream(known, "/withheld"))[-1][1]["message"]["withheld"] is True
    assert list(browser.stream(known, "/error"))[-1][0] == "error"
    assert list(browser.stream(known, "/drop"))[-1][0] == "status"
    assert list(browser.stream(known, "/drop /denied"))[-1][0] == "delta"
    slow = browser.stream(known, "/slow")
    next(slow)
    assert browser.refused("POST", f"/ember/conversations/{known}/messages", {"text": "x"}) == (
        "conversation_busy"
    )
    path = f"/ember/conversations/{known}"
    assert browser.do("POST", f"{path}/cancel", {}, c.CANCELLED) == {"cancelled": True}
    assert list(slow)[-1][1]["message"]["stop_reason"] == "cancelled"
    assert browser.send("DELETE", f"/api/v1{path}").status == 204


@pytest.mark.parametrize(
    ("argument", "path", "code"),
    [
        ("--core=down", "/memories", "core_unavailable"),
        ("--ember=down", "/ember/conversations", "ember_unavailable"),
    ],
)
def test_parts_can_be_missing(tmp_path: Path, argument: str, path: str, code: str) -> None:
    server, browser = serve(tmp_path, argument)
    browser.login(fixture.LOGIN_CODE)
    assert browser.refused("GET", path) == code
    browser.get("/status", c.STATUS)
    server.shutdown()
    server.server_close()
