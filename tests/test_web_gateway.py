"""The real gateway in front of the real core, spoken to as a browser would."""

from __future__ import annotations

import http.client
import json
import os
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from hearth.web import login
from hearth.web.errors import WebError
from tests import stub_ember
from tests import web_contract as c
from tests.conftest import error_code
from tests.harness import SRC, Site, wait_until
from tests.web_harness import PROVIDER, PURPOSE, Entry, empty_site, share, sockets

NEW = {
    "scope": "project:demo", "kind": "fact", "title": "Title",
    "body": "Synthetic text Searchable \u51b3\u5b9a",  # "decide" in Chinese
}  # fmt: skip
CHAT = f"/ember/conversations/{stub_ember.CONVERSATION}"


@pytest.fixture
def entry(tmp_path: Path) -> Entry:
    entry = Entry(Site(tmp_path), tmp_path)
    entry.start()
    return entry


@pytest.fixture
def browser(entry: Entry) -> c.Browser:
    return entry.browser()


@pytest.fixture
def stub(entry: Entry) -> Iterator[stub_ember.StubEmber]:
    stub = stub_ember.StubEmber(entry.ember_socket)
    yield stub
    stub.release.set()
    stub.close()


# -- who gets in -----------------------------------------------------------------------


def test_listens_on_loopback_only(entry: Entry) -> None:
    assert entry.process is not None
    assert sockets(entry.process.pid) == [("0100007F", entry.port)]
    for address in ("0.0.0.0", "::", "192.0.2.1", "localhost"):
        refused = entry.spawn("--address", address)
        out, err = refused.communicate(timeout=20)
        assert refused.returncode == 1 and "only 127.0.0.1 is allowed" in err, err


def test_a_code_works_once_and_never_shows_up_again(entry: Entry) -> None:
    browser = c.Browser(entry.port)
    assert browser.get("/session", c.SESSION) == {
        "authenticated": False, "csrf_token": None, "expires_at": None, "dev_fixture": False,
    }  # fmt: skip
    old, code = entry.code(), entry.code()
    stored = entry.state / login.CODE_FILE
    assert code.replace("-", "") not in stored.read_text()
    assert stored.stat().st_mode & 0o777 == 0o600
    assert browser.login(old).code == "login_code_rejected"  # replaced by the newer one
    assert browser.login("0" * 20).code == "login_code_rejected"
    reply = browser.login(f" {code.lower().replace('-', ' ')} ")
    assert reply.status == 200 and code not in str(reply)
    assert reply.cookies[0].endswith("; Path=/; HttpOnly; SameSite=Strict")
    assert not stored.exists()
    assert c.Browser(entry.port).login(code).code == "login_code_rejected"
    log = entry.stop()
    assert "hearth-web" not in log and code not in log  # nothing but the ready line


def test_every_path_needs_a_session(entry: Entry) -> None:
    stranger = c.Browser(entry.port)
    memory = entry.site.d
    for path in (
        "/status", "/scopes", "/agents", "/memories", f"/memories/{memory}", "/grants",
        "/grant-requests", "/audit", "/ember/conversations", CHAT, "/unknown",
    ):  # fmt: skip
        assert stranger.refused("GET", path) == "unauthenticated"
    stranger.cookie = "hearth_session=guess"
    assert stranger.refused("GET", "/memories") == "unauthenticated"
    assert stranger.refused("DELETE", f"/memories/{memory}") == "unauthenticated"
    assert stranger.refused("DELETE", "/session") == "unauthenticated"


def test_the_cookie_or_the_token_alone_is_worth_nothing(
    entry: Entry, browser: c.Browser
) -> None:
    """Every port of 127.0.0.1 gets the cookie, so whoever replays it must get nothing."""
    other = entry.browser()
    path = f"/memories/{entry.site.d}"
    title = browser.get(path, c.MEMORY)["title"]
    for name, values in (
        ("X-Hearth-CSRF", (None, "", "x", other.csrf)),
        ("Cookie", (None, "hearth_session=", "hearth_session=x", other.cookie)),
    ):
        for value in values:
            for method, where in (
                ("GET", path), ("GET", "/memories"), ("GET", "/status"), ("GET", "/audit"),
                ("PATCH", path), ("DELETE", path), ("POST", "/memories"), ("DELETE", "/session"),
                ("POST", f"{CHAT}/messages"),
            ):  # fmt: skip
                reply = browser.send(method, f"/api/v1{where}", NEW, {name: value})
                assert (reply.status, reply.code) == (401, "unauthenticated")
                assert title not in str(reply.json) and not reply.cookies
            seen = browser.send("GET", "/api/v1/session", headers={name: value})
            assert seen.json == {
                "authenticated": False, "csrf_token": None, "expires_at": None,
                "dev_fixture": False,
            }  # fmt: skip
            assert not seen.cookies
    assert browser.get(path, c.MEMORY)["version"] == 1  # neither changed nor logged out


def test_a_second_tab_joins_the_session(entry: Entry, browser: c.Browser) -> None:
    c.check_two_secrets(browser, entry.code)


def test_foreign_hosts_origins_and_sites_are_refused(entry: Entry, browser: c.Browser) -> None:
    port = entry.port
    for host in ("evil.example", f"evil.example:{port}", "127.0.0.1", f"127.0.0.1:{port + 1}",
                 f"[::1]:{port}", ""):  # fmt: skip
        assert browser.refused("GET", "/memories", Host=host) == "host_rejected"
        assert browser.send("GET", "/", headers={"Host": host}).code == "host_rejected"
    for origin in ("http://evil.example", "null", f"https://127.0.0.1:{port}",
                   f"http://localhost:{port}", None):  # fmt: skip
        assert browser.refused("POST", "/memories", NEW, Origin=origin) == "origin_rejected"
        assert browser.refused("POST", "/session", {"code": "x"}, Origin=origin) == (
            "origin_rejected"
        )
    for site in ("cross-site", "same-site", "none"):
        assert browser.refused("GET", "/memories", **{"Sec-Fetch-Site": site}) == (
            "origin_rejected"
        )
    assert browser.refused("GET", "/memories", Origin="http://evil.example") == "origin_rejected"
    script = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"}
    assert browser.send("GET", "/app.js", headers=dict(script)).code == "origin_rejected"
    link = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}
    assert browser.send("GET", "/", headers=dict(link)).status == 200
    # A name for loopback is fine, also through a forward of the same port.
    named = {"Host": f"localhost:{port}"}
    assert browser.send("GET", "/api/v1/memories", headers=dict(named)).status == 200
    preflight = browser.send("OPTIONS", "/api/v1/memories", headers={"X-Hearth-CSRF": None})
    assert preflight.status == 401
    assert not any(name.startswith("access-control") for name in preflight.headers)


def test_headers_forbid_storing_framing_and_inline_code(entry: Entry, browser: c.Browser) -> None:
    for path in ("/", "/app.js", "/api/v1/status", "/api/v1/memories/x", "/missing"):
        headers = browser.send("GET", path).headers
        assert headers["cache-control"] == "no-store"
        policy = headers["content-security-policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy
        assert "frame-ancestors 'none'" in policy
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "no-referrer"
        assert "server" not in headers


def test_static_files_cannot_lead_outside(tmp_path: Path) -> None:
    entry = Entry(Site(tmp_path), tmp_path)
    (entry.web / ".secret.js").write_text("x")
    (entry.web / "notes.txt").write_text("x")
    (entry.web / "link.js").symlink_to(entry.site.owner_file)
    (entry.web / "folder").symlink_to(tmp_path)
    entry.start()
    browser = c.Browser(entry.port)
    assert browser.send("GET", "/").headers["content-type"] == "text/html; charset=utf-8"
    assert browser.send("GET", "/app.js").body == b"export {};"
    for path in ("/.secret.js", "/notes.txt", "/link.js", "/folder/owner.credential", "/folder/",
                 "/../owner.credential", "/%2e%2e/owner.credential", "/..%2fowner.credential",
                 "/app.js/", "//app.js", "/app.js%00", "/x"):  # fmt: skip
        assert browser.send("GET", path).code == "not_found", path
    assert browser.send("POST", "/app.js").code == "method_not_allowed"


def test_malformed_and_oversized_requests(entry: Entry, browser: c.Browser) -> None:
    def post(raw: bytes, **headers: str | None) -> str:
        return browser.send("POST", "/api/v1/memories", headers=headers, raw=raw).code

    for raw in (b"", b"{", b"[]", b'{"a":1,"a":2}', b'{"a":NaN}', b"\xff", b"[" * 100_000):
        assert post(raw) == "invalid_request"
    assert post(b"{}", **{"Content-Type": "text/plain"}) == "unsupported_media_type"
    assert post(b"{}", **{"Content-Type": None}) == "unsupported_media_type"
    assert post(b"x" * (512 * 1024 + 1)) == "body_too_large"
    assert post(b"{}", **{"Content-Length": "999999999999"}) == "body_too_large"
    assert browser.refused("PUT", "/memories") == "method_not_allowed"
    for path in ("/memories?limit=0", "/memories?limit=101", "/memories?limit=x",
                 "/memories?surprise=1", "/memories?q=a&q=b", "/memories?cursor=%21",
                 "/memories?cursor=WzFd", "/memories?q=%ff"):  # fmt: skip
        assert browser.refused("GET", path) == "invalid_request", path
    chunked = http.client.HTTPConnection("127.0.0.1", entry.port, timeout=30)
    head = {k: v for k, v in browser.headers("POST").items() if v is not None}
    pieces = iter([b"x" * 65536] * 9)
    try:
        chunked.request("POST", "/api/v1/memories", pieces, head, encode_chunked=True)
        assert json.loads(chunked.getresponse().read())["error"]["code"] == "body_too_large"
    except (BrokenPipeError, ConnectionResetError):
        pass  # it hung up before everything was sent, which is as good
    finally:
        chunked.close()
    browser.get("/status", c.STATUS)


def test_sessions_end_by_logout_time_and_restart(
    entry: Entry, browser: c.Browser, tmp_path: Path
) -> None:
    other = entry.browser()
    out = browser.send("DELETE", "/api/v1/session")
    assert out.status == 204 and "Max-Age=0" in out.cookies[0]
    assert browser.refused("GET", "/memories") == "unauthenticated"
    code = entry.code()
    entry.stop()
    entry.start()
    assert other.refused("GET", "/memories") == "unauthenticated"
    assert other.login(code).code == "login_code_rejected"  # codes do not survive either


def test_session_and_code_life_times(tmp_path: Path) -> None:
    now = [1000.0]
    os.chmod(tmp_path, 0o700)
    sessions = login.Sessions(tmp_path, clock=lambda: now[0])

    def opened() -> list[str]:
        code = login.issue_code(tmp_path)
        record = json.loads((tmp_path / login.CODE_FILE).read_text())
        record["expires_at"] = now[0] + login.CODE_SECONDS
        (tmp_path / login.CODE_FILE).write_text(json.dumps(record))
        return [code]

    code = opened()[0]
    now[0] += login.CODE_SECONDS
    with pytest.raises(WebError):
        sessions.open(code)
    both = sessions.open(opened()[0])[:2]

    def found(active: bool) -> login.Session | None:
        return sessions.find([both[0]], both[1], active=active)

    now[0] += login.IDLE_SECONDS - 1
    assert found(active=False)
    assert sessions.find([both[0]], "x", active=True) is None  # nor is a stolen cookie
    now[0] += 1
    assert found(active=False) is None  # a poll was no activity
    both = sessions.open(opened()[0])[:2]
    for _ in range(12):
        now[0] += 3600 - 1
        assert found(active=True)
    now[0] += 12
    assert found(active=True) is None  # never longer than twelve hours


# -- the owner's data ------------------------------------------------------------------


def test_memories_are_listed_edited_and_deleted(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    rows = browser.all("/memories?limit=1", c.MEMORIES)
    assert [row["memory_id"] for row in rows] == [site.p, site.d]
    assert rows[1]["status"] == "agent_claim" and rows[1]["author"]["name"] == "agent-a"
    assert "Synthetic secret content" in rows[0]["snippet"]
    made = browser.do("POST", "/memories", NEW, c.MEMORY, 201)
    assert (made["status"], made["version"], made["evidence"]) == ("user_confirmed", 1, None)
    path = f"/memories/{made['memory_id']}"
    for query, count in (("q=searchable", 1), ("q=decision", 2), ("q=none", 0),
                         ("q=%E5%86%B3%E5%AE%9A", 1),  # the Chinese word
                         ("status=agent_claim", 1), ("scope=project:demo", 1),
                         ("kind=decision&status=user_confirmed", 1)):  # fmt: skip
        assert len(browser.all(f"/memories?{query}", c.MEMORIES)) == count, query
    assert {row["scope"]: row["count"] for row in browser.all("/scopes", c.SCOPES)} == {
        "project:demo": 1, site.SCOPE: 2,
    }  # fmt: skip

    change = {
        "expected_version": 1, "evidence": "Synthetic origin",
        "occurred_at": "2026-12-30T10:00+08:00",
    }  # fmt: skip
    edited = browser.do("PATCH", path, change, c.MEMORY)
    assert (edited["version"], edited["title"], edited["body"]) == (2, "Title", NEW["body"])
    assert browser.refused("PATCH", path, change) == "version_conflict"
    cleared = browser.do("PATCH", path, {"expected_version": 2, "evidence": None}, c.MEMORY)
    assert cleared["evidence"] is None and cleared["occurred_at"] == change["occurred_at"]
    assert [row["version"] for row in browser.all(f"{path}/versions?limit=1", c.VERSIONS)] == [
        1, 2, 3,
    ]  # fmt: skip
    assert browser.get(f"{path}?version=1", c.MEMORY)["superseded_by"] == 2
    for bad in ({}, {"expected_version": 3}, {"expected_version": "3", "title": "x"},
                {"expected_version": 3, "scope": "x"}, {"expected_version": 3, "title": ""},
                {"expected_version": 3, "title": None}, {"title": "x"},
                {"expected_version": 3, "kind": "secret"}):  # fmt: skip
        assert browser.refused("PATCH", path, bad) == "invalid_request", bad
    assert browser.send("DELETE", f"/api/v1{path}").status == 204
    assert browser.refused("GET", path) == "not_found"
    assert browser.refused("GET", "/memories/mem_1") == "not_found"


def test_claims_are_confirmed_by_version(entry: Entry, browser: c.Browser) -> None:
    site, path = entry.site, f"/memories/{entry.site.d}"
    site.claim(site.d, title="New claim", body="Synthetic new claim")
    assert browser.do("POST", f"{path}/confirm", {"version": 1}, c.MEMORY)["status"] == (
        "user_confirmed"
    )
    # The newer claim stays a claim beside it.
    assert [row["status"] for row in browser.all(f"{path}/versions", c.VERSIONS)] == [
        "user_confirmed", "agent_claim",
    ]  # fmt: skip
    assert browser.get(f"{path}?version=1", c.MEMORY)["superseded_by"] is None
    assert browser.do("POST", f"{path}/dispute", {"version": 2}, c.MEMORY)["status"] == "disputed"
    assert browser.refused("POST", f"{path}/confirm", {}) == "invalid_request"
    assert browser.refused("POST", f"{path}/confirm", {"version": 3}) == "not_found"
    assert browser.all("/grants", c.GRANTS) == []  # confirming shares nothing


def test_requests_are_previewed_then_decided(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    ask = {"memory_id": site.d, "version": 1, "fields": ["title", "body"], "purpose": site.PURPOSE}
    site.owner.call("agent_requesting", {"agent_id": site.b_id, "allowed": True})
    first = site.b.call("access_request", ask)["access_request_id"]
    second = site.b.call("access_request", {**ask, "fields": ["title"]})["access_request_id"]
    ghost = {**ask, "memory_id": "mem_" + "0" * 32}
    third = site.b.call("access_request", ghost)["access_request_id"]
    rows = browser.all("/grant-requests?limit=2", c.REQUESTS)
    assert [row["access_request_id"] for row in rows] == [first, second, third]
    assert site.BODY not in str(rows)

    path = f"/grant-requests/{first}"
    preview = browser.get(path, c.REQUEST)["preview"]
    assert preview["content"] == {"title": "Storage plan", "body": site.BODY}
    assert preview["recipient_chain"][0]["recipient_name"] == "agent-b"
    body = {name: preview[name] for name in ("proposal", "digest")}
    widened = {**preview["proposal"], "fields": ["title", "body", "evidence"]}
    assert browser.refused("POST", f"{path}/approve", {**body, "proposal": widened}) == "conflict"
    assert browser.refused("POST", f"/grant-requests/{second}/approve", body) == "invalid_request"
    assert browser.refused("POST", "/grants", body) == "invalid_request"  # not a free proposal
    assert error_code(site.b.call, "memory_get", site.read()) == "not_found"
    assert preview["still_needed"] == ["disclose"]
    grant = browser.do("POST", f"{path}/approve", body, c.APPROVED)["grant_id"]
    assert error_code(site.b.call, "memory_get", site.read()) == "not_found"  # reading alone
    (alone,) = browser.all("/grants", c.GRANTS)
    assert (alone["gives_access"], alone["still_needed"]) == (False, ["disclose"])
    disclosed = site.grant_one(
        fields=["title", "body"], action="disclose", recipient=site.PROVIDER
    )
    assert site.b.call("memory_get", site.read())["fields"]["body"] == site.BODY
    assert browser.refused("POST", f"{path}/approve", body) == "not_found"

    assert browser.get(f"/grant-requests/{third}", c.REQUEST)["preview"] is None
    for waiting in (second, third):
        browser.do("POST", f"/grant-requests/{waiting}/deny", {}, c.DENIED)
    assert browser.all("/grant-requests", c.REQUESTS) == []

    shown = {row["grant_id"]: row for row in browser.all("/grants", c.GRANTS)}
    assert shown.keys() == {grant, disclosed}
    assert shown[grant]["effective_state"] == "active"
    assert shown[grant]["memory_title"] == "Storage plan"
    assert all(row["gives_access"] for row in shown.values())
    revoked = browser.do("POST", f"/grants/{grant}/revoke", {}, c.GRANT)
    assert revoked["effective_state"] == "revoked" and revoked["revoked_at"]
    assert error_code(site.b.call, "memory_get", site.read()) == "not_found"
    browser.do("POST", f"/grants/{grant}/revoke", {}, c.GRANT)  # harmless
    assert browser.refused("POST", f"/grants/grt_{'0' * 32}/revoke", {}) == "not_found"


def test_proposals_are_reviewed_corrected_and_rejected(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    site.a.call("memory_propose", site.memory(body="Use a cloud database"))  # the title of D
    morning, at_ten = "Meetings are in the morning", "Meetings are at ten in the morning"
    site.a.call("memory_propose", site.memory(title="Meeting time", body=morning))
    site.a.call("memory_propose", site.memory(title="Small talk", body="The weather is nice today"))
    rows = browser.all("/proposals?state=pending&limit=2", c.PROPOSALS)
    assert [row["title"] for row in rows] == ["Small talk", "Meeting time", "Storage plan"]
    assert [row["conflicts"] for row in rows] == [[], [], ["same_title"]]
    small, meeting, storage = (f"/proposals/{row['proposal_id']}" for row in rows)
    assert browser.all(f"/proposals?agent_id={site.b_id}", c.PROPOSALS) == []

    # Rejected: nothing is remembered, and it cannot be decided again.
    count = len(browser.all("/memories", c.MEMORIES))
    browser.do("POST", f"{small}/reject", {}, c.REJECTED)
    assert browser.refused("POST", f"{small}/reject", {}) == "already_decided"
    digest = browser.get(small, c.PROPOSAL)["digest"]
    decide = {"digest": digest, "revoke_older_grants": False}
    assert browser.refused("POST", f"{small}/approve", decide) == "already_decided"
    assert len(browser.all("/memories", c.MEMORIES)) == count

    # Corrected: the owner's words, with where they came from.
    shown = browser.get(meeting, c.PROPOSAL)
    assert (shown["body"], shown["conflicts"], shown["current"]) == (morning, [], None)
    for wrong in ({}, {"digest": shown["digest"]}, {**decide, "extra": 1},
                  {**decide, "digest": shown["digest"], "correction": {}},
                  {**decide, "digest": shown["digest"], "correction": {"scope": "x"}},
                  {**decide, "digest": shown["digest"], "replaces_memory_id": site.d}):  # fmt: skip
        assert browser.refused("POST", f"{meeting}/approve", wrong) == "invalid_request", wrong
    decide = {
        "digest": shown["digest"], "revoke_older_grants": False,
        "correction": {"body": at_ten, "evidence": None},
    }  # fmt: skip
    saved = browser.do("POST", f"{meeting}/approve", decide, c.SAVED)
    assert (saved["state"], saved["version"]) == ("corrected", 1)
    made = browser.get(f"/memories/{saved['memory_id']}", c.MEMORY)
    assert (made["body"], made["status"]) == (at_ten, "user_confirmed")
    assert made["author"]["kind"] == "owner"
    assert made["origin"] == {
        "proposal_id": meeting.removeprefix("/proposals/"), "agent_id": site.a_id,
        "agent_name": "agent-a", "corrected": True,
    }  # fmt: skip
    assert browser.get(meeting, c.PROPOSAL)["body"] == morning  # kept as proposed

    # Saved as the next version of the memory it conflicts with; the old grants are stopped.
    grants = {site.grant(), *(row["grant_id"] for row in browser.all("/grants", c.GRANTS))}
    shown = browser.get(storage, c.PROPOSAL)
    assert [(i["type"], i["memory_id"]) for i in shown["conflicts"]] == [("same_title", site.d)]
    assert {row["grant_id"] for row in shown["older_grants"]} == grants and len(grants) == 2
    listed = {row["grant_id"]: row["gives_access"] for row in browser.all("/grants", c.GRANTS)}
    assert {row["grant_id"]: row["gives_access"] for row in shown["older_grants"]} == listed
    alone = {"digest": shown["digest"], "revoke_older_grants": True}  # a new memory stops none
    assert browser.refused("POST", f"{storage}/approve", alone) == "invalid_request"
    decide = {
        "digest": shown["digest"], "revoke_older_grants": True, "replaces_memory_id": site.d,
    }  # fmt: skip
    saved = browser.do("POST", f"{storage}/approve", decide, c.SAVED)
    assert (saved["state"], saved["memory_id"], saved["version"]) == ("approved", site.d, 2)
    assert len(saved["revoked_grants"]) == 2
    assert not any(row["gives_access"] for row in browser.all("/grants", c.GRANTS))
    now = browser.get(f"/memories/{site.d}", c.MEMORY)
    assert (now["author"]["kind"], now["origin"]["corrected"]) == ("agent", False)
    assert error_code(site.b.call, "memory_get", site.read()) == "not_found"

    events = browser.all(f"/audit?proposal_id={storage.removeprefix('/proposals/')}", c.AUDIT)
    assert {("agent-a", "proposal.create"), (None, "proposal.approve")} <= {
        (row["actor_name"], row["action"]) for row in events
    }
    assert browser.send("DELETE", f"/api/v1{small}").status == 204
    assert browser.refused("GET", small) == "not_found"


def test_agents_are_allowed_to_propose_and_disabled(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    path, new = f"/agents/{site.b_id}", site.memory(title="New")
    assert error_code(site.b.call, "memory_propose", new) == "forbidden"
    change = {"scope": site.SCOPE, "allowed": True}
    assert browser.do("POST", f"{path}/proposing", change, c.AGENT)["propose_scopes"] == [
        site.SCOPE
    ]
    assert site.b.call("memory_propose", new)["status"] == "waits_for_owner"
    change["allowed"] = False
    assert browser.do("POST", f"{path}/proposing", change, c.AGENT)["propose_scopes"] == []
    assert error_code(site.b.call, "memory_propose", new) == "forbidden"
    assert len(browser.all("/proposals?state=pending", c.PROPOSALS)) == 1  # it stays
    assert browser.do("POST", f"{path}/disable", {}, c.AGENT)["status"] == "disabled"
    assert error_code(site.b.call, "memory_list", {}) == "unauthenticated"
    assert browser.refused("POST", f"{path}/disable", {}) == "not_found"


def test_asking_for_access_is_allowed_and_ends_with_the_recipient(
    entry: Entry, browser: c.Browser
) -> None:
    site = entry.site
    path = f"/agents/{site.b_id}/requesting"
    assert error_code(site.b.call, "access_request", site.read()) == "forbidden"
    assert browser.refused("POST", path, {"allowed": "yes"}) == "invalid_request"
    assert browser.do("POST", path, {"allowed": True}, c.AGENT)["may_request_access"] is True
    asked = site.b.call("access_request", site.read())["access_request_id"]
    preview = browser.get(f"/grant-requests/{asked}", c.REQUEST)["preview"]
    body = {name: preview[name] for name in ("proposal", "digest")}
    provider = {"agent_id": site.b_id}
    site.owner.call("provider_add", {"recipient": "provider:other"})
    for name in ("provider:other", site.PROVIDER):  # and back
        site.owner.call("agent_provider", {**provider, "model_provider": name})
    shown = browser.get(f"/grant-requests/{asked}", c.REQUEST)
    assert (shown["cannot_approve"], shown["preview"]) == ("recipient_changed", None)
    assert browser.refused("POST", f"/grant-requests/{asked}/approve", body) == "request_outdated"
    assert browser.do("POST", path, {"allowed": False}, c.AGENT)["may_request_access"] is False
    assert error_code(site.b.call, "access_request", site.read()) == "forbidden"
    assert len(browser.all("/grant-requests", c.REQUESTS)) == 1  # it stays until denied
    browser.do("POST", f"/grant-requests/{asked}/deny", {}, c.DENIED)
    assert browser.all("/grants", c.GRANTS) == []


def test_nothing_can_be_shared_without_a_declared_recipient(
    entry: Entry, browser: c.Browser
) -> None:
    site = entry.site
    site.grant()
    site.owner.call("agent_provider", {"agent_id": site.b_id, "model_provider": "none"})
    agent = next(a for a in browser.all("/agents", c.AGENTS) if a["agent_id"] == site.b_id)
    assert agent["recipient_declared"] is False
    for row in browser.all("/grants", c.GRANTS):
        assert (row["effective_state"], row["gives_access"]) == ("active", False)
        assert row["still_needed"] == ["declare_recipient", "approve_again"]
    terms = {
        "agent_id": site.b_id, "memory_id": site.d, "version": 1, "fields": ["body"],
        "purpose": site.PURPOSE, "action": "read", "duration_seconds": 60,
    }  # fmt: skip
    assert browser.refused("POST", "/grants/preview", terms) == "recipient_not_declared"


def test_a_change_after_the_preview_stops_the_approval(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    terms = {
        "agent_id": site.b_id, "memory_id": site.p, "version": 1, "fields": ["title", "body"],
        "purpose": site.PURPOSE, "action": "read", "duration_seconds": 60,
    }  # fmt: skip
    shown = browser.do("POST", "/grants/preview", terms, c.PREVIEW)
    browser.do("PATCH", f"/memories/{site.p}", {"expected_version": 1, "body": "Changed"}, c.MEMORY)
    body = {name: shown[name] for name in ("proposal", "digest")}
    assert browser.refused("POST", "/grants", body) == "conflict"
    for change in ({"purpose": "never registered"}, {"version": 9}):
        assert browser.refused("POST", "/grants/preview", {**terms, **change}) == "not_found"
    wrong: list[dict[str, Any]] = [
        {"action": "disclose"}, {"recipient": f"agent:{site.a_id}"}, {"fields": []},
        {"fields": ["secret"]}, {"duration_seconds": 0}, {"extra": 1},
    ]  # fmt: skip
    for change in wrong:
        assert browser.refused("POST", "/grants/preview", {**terms, **change}) == (
            "invalid_request"
        ), change


def test_owner_shares_with_an_agent_that_has_a_model(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    site.owner.call("purpose_add", {"purpose": PURPOSE})
    site.owner.call("provider_add", {"recipient": PROVIDER})
    made = site.owner.call("agent_add", {"name": "ember", "model_provider": PROVIDER})
    agent = site.client("agent", made["token"])
    ember = next(row for row in browser.all("/agents", c.AGENTS) if row["is_ember"])
    assert (ember["agent_id"], ember["purpose"], ember["model_provider"]) == (
        made["agent_id"], PURPOSE, PROVIDER,
    )  # fmt: skip
    assert made["token"] not in str(browser.all("/agents", c.AGENTS))

    def found() -> int:
        answer = agent.call("memory_search", {"query": "storage", "purpose": PURPOSE})
        return len(answer["items"])

    read, disclose = share(browser, made["agent_id"], site.d)
    assert found() == 1
    browser.do("POST", f"/grants/{disclose}/revoke", {}, c.GRANT)
    assert found() == 0  # reading alone would hand it to the model behind the agent
    grants = browser.all(f"/grants?memory_id={site.d}&effective_state=active", c.GRANTS)
    assert [row["grant_id"] for row in grants] == [read]


def test_imported_grants_are_shown_as_inactive(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    site.grant()
    bundle = entry.root / "bundle.zip"
    with open(bundle, "xb") as out:
        os.chmod(bundle, 0o600)
        site.owner.call("bundle_export", {}, descriptor=out.fileno())
    other_root = entry.root / "second"
    second = Entry(empty_site(other_root), other_root)
    with open(bundle, "rb") as source:
        second.site.owner.call("bundle_import", {}, descriptor=source.fileno())
    second.start()
    reader = second.browser()
    grants = reader.all("/grants", c.GRANTS)
    assert {row["action"] for row in grants} == {"read", "disclose"}
    for grant in grants:
        assert (grant["effective_state"], grant["approved_at"]) == ("imported_inactive", None)
        assert (grant["gives_access"], grant["still_needed"]) == (False, [])
    imported = reader.get(f"/memories/{site.p}", c.MEMORY)
    assert imported["status"] == "unverified_import"  # it was confirmed only over there
    assert next(row for row in reader.all("/agents", c.AGENTS) if row["status"] == "disabled")


def test_audit_is_newest_first_and_free_of_content(entry: Entry, browser: c.Browser) -> None:
    site = entry.site
    grant = site.grant()
    site.b.call("memory_get", site.read())
    assert error_code(site.b.call, "memory_get", site.read(memory_id=site.p)) == "not_found"
    rows = browser.all("/audit?limit=7", c.AUDIT)
    numbers = [row["seq"] for row in rows]
    assert numbers == list(range(numbers[0], 0, -1))
    released = browser.all(f"/audit?grant_id={grant}&result=released", c.AUDIT)
    assert [(row["actor_name"], row["reason"]) for row in released] == [("agent-b", "grant_valid")]
    denied = browser.all("/audit?actor=agent&result=denied&limit=1", c.AUDIT)
    assert [row["memory_id"] for row in denied] == [site.p]
    text = json.dumps(browser.all("/audit?limit=200", c.AUDIT), ensure_ascii=False)
    token = site.owner_file.read_text().strip()
    for secret in (site.BODY, "Synthetic secret content", "Storage plan", token):
        assert secret not in text
    assert "peer_uid" not in text
    newest = browser.get("/audit?limit=1", c.AUDIT)["items"][0]
    assert (newest["action"], newest["actor_kind"]) == ("audit.read", "owner")


# -- when parts fail -------------------------------------------------------------------


def test_core_failures_are_reported_and_survived(entry: Entry, browser: c.Browser) -> None:
    up = {"state": "ok", "mode": "single-user", "agents_isolated_from_each_other": False}
    status = browser.get("/status", c.STATUS)
    assert status["core"] == up
    assert status["ember"] == {"state": "unavailable"} and status["model"]["state"] == "unknown"
    before = len(entry.site.audit())
    for _ in range(5):
        browser.get("/status", c.STATUS)
    assert len(entry.site.audit()) == before  # polling does not fill the audit log
    entry.site.core.kill()
    assert browser.get("/status", c.STATUS)["core"]["state"] == "unavailable"
    for method, path in (("GET", "/memories"), ("GET", "/audit"), ("POST", "/memories")):
        assert browser.refused(method, path, NEW) == "core_unavailable"
    assert browser.send("GET", "/").status == 200
    entry.site.core.start()
    assert browser.get("/status", c.STATUS)["core"] == up
    assert len(browser.all("/memories", c.MEMORIES)) == 2
    log = entry.stop()
    assert set(log.splitlines()) == {"hearth-web: 503 core_unavailable"}


def test_a_refused_owner_credential_is_not_the_browsers_fault(tmp_path: Path) -> None:
    site = Site(tmp_path)
    entry = Entry(site, tmp_path)
    site.owner_file.write_text("hearth_owner_wrong")
    entry.start()
    browser = entry.browser()
    assert browser.refused("GET", "/memories") == "core_unavailable"


def test_nothing_secret_reaches_the_browser_or_the_log(entry: Entry, browser: c.Browser) -> None:
    secrets = [entry.site.owner_file.read_text().strip(), str(entry.site.core.owner_socket)]
    paths = ("/", "/api/v1/session", "/api/v1/status", "/api/v1/agents", "/api/v1/audit",
             "/api/v1/memories/x", "/api/v1/ember/conversations")  # fmt: skip
    seen = "".join(str(browser.send("GET", path)) for path in paths)
    query = "/api/v1/memories?q=private-words&surprise=1"
    seen += str(browser.send("GET", query))
    log = entry.stop()
    for secret in (*secrets, "hearth_owner_", "hearth_agent_"):
        assert secret not in seen and secret not in log
    assert "private-words" not in log and browser.csrf and browser.csrf not in log


# -- Ember, as a stub that only speaks the protocol ------------------------------------


def test_only_words_and_ids_go_to_ember(
    entry: Entry, browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    source = {"memory_id": entry.site.d, "title": "Storage plan", "version": 1,
              "status": "agent_claim", "scope": None}  # fmt: skip
    call = {"call_id": "c1", "tool": "memory_search", "error": None}
    stub.script = [
        ("status", {"status": "searching", "internal": 1}),
        ("surprise", {"x": 1}),
        ("tool_call", {**call, "state": "started", "result_count": None}),
        ("tool_call", {**call, "state": "finished", "result_count": None}),
        ("sources", {"sources": [source]}),
        ("delta", {"text": "<b>x</b>\n\nevent: done"}),
        ("done", {"message": stub_ember.message(1, sources=[source], extra="x")}),
    ]
    asked = "\u5b58\u50a8\u65b9\u6848\uff1f"  # in Chinese: "The storage plan?"
    events = list(browser.stream(stub_ember.CONVERSATION, asked))
    assert [name for name, _ in events] == [
        "status", "tool_call", "tool_call", "sources", "delta", "done",
    ]  # fmt: skip
    assert events[3][1]["sources"] == [{**source, "scope": entry.site.SCOPE}]
    assert events[4][1]["text"] == "<b>x</b>\n\nevent: done"  # it cannot forge an event
    stub.messages = [
        {"message_id": f"msg_{2:032x}", "role": "user", "created_at": stub_ember.NOW,
         "withheld": False, "text": "A question"},
        stub_ember.message(1, sources=[source]),
        stub_ember.withheld(3, text="must not pass", sources=[source]),
    ]  # fmt: skip
    shown = browser.get(CHAT, c.TRANSCRIPT)["messages"]
    assert shown[2] == stub_ember.withheld(3)
    browser.do("POST", "/ember/conversations", {}, c.CONVERSATION, 201)
    browser.get("/ember/conversations", c.CONVERSATIONS)
    browser.do("POST", f"{CHAT}/cancel", {}, c.CANCELLED)
    assert browser.send("DELETE", f"/api/v1{CHAT}").status == 204
    assert browser.get("/status", c.STATUS)["model"] == {"state": "ok", "name": "stub"}

    sent = {frame["method"]: frame["params"] for frame in stub.requests if "method" in frame}
    known = {"conversation_id": stub_ember.CONVERSATION}
    assert sent == {
        "send": {**known, "text": asked}, "conversation_get": known,
        "conversation_create": {}, "conversation_list": {"limit": 50}, "cancel": known,
        "conversation_delete": known, "health": {},
    }  # fmt: skip
    assert [f for f in stub.requests if "method" not in f][0] == {"protocol": 1}


def test_earlier_messages_are_asked_for_with_what_the_last_page_gave(
    browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    stub.before = 41  # Ember counts, the browser gets an opaque string
    cursor = browser.get(CHAT, c.TRANSCRIPT)["before"]
    stub.before = None
    assert browser.get(f"{CHAT}?before={cursor}", c.TRANSCRIPT)["before"] is None
    asked = [f["params"] for f in stub.requests if f.get("method") == "conversation_get"]
    assert [params.get("before") for params in asked] == [None, 41]
    for wrong in ("x", "0", "-1", "1.5", "9" * 19):
        assert browser.refused("GET", f"{CHAT}?before={wrong}") == "invalid_request", wrong


def test_ember_refusals_keep_known_codes_only(
    browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    for code, seen in (
        ("conversation_busy", "conversation_busy"), ("model_unavailable", "model_unavailable"),
        ("core_unavailable", "core_unavailable"), ("not_found", "not_found"),
        ("unauthenticated", "internal_error"), ("new_code", "internal_error"),
    ):  # fmt: skip
        stub.failure = code
        reply = browser.send("POST", f"/api/v1{CHAT}/messages", {"text": "x"})
        assert reply.code == seen and b"secret detail" not in reply.body
    stub.failure = None
    for text in ("", "  ", "x" * 4001, None, 5):
        assert browser.refused("POST", f"{CHAT}/messages", {"text": text}) == "invalid_request"
    stub.script = [("delta", {"text": "x"}), ("error", {"code": "timeout", "message": "secret"})]
    events = list(browser.stream(stub_ember.CONVERSATION, "x"))
    assert events[-1][0] == "error" and "secret" not in str(events)
    stub.model = {"state": "loading", "name": "stub"}
    assert browser.get("/status", c.STATUS)["model"]["state"] == "loading"


def test_an_answer_without_deltas_arrives_as_soon_as_it_is_there(
    browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    stub.script = [
        ("status", {"status": "checking"}), ("wait", {}),
        ("done", {"message": stub_ember.message(1)}),
    ]  # fmt: skip
    stream = browser.stream(stub_ember.CONVERSATION, "x")
    assert next(stream) == ("status", {"status": "checking"})
    began = time.monotonic()
    stub.release.set()
    assert next(stream)[0] == "done"
    assert time.monotonic() - began < 1


def test_ember_rechecks_after_a_withdrawal_and_is_not_told_which(
    entry: Entry, browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    def asked() -> list[object]:
        return [f["params"] for f in stub.requests if f.get("method") == "recheck"]

    entry.site.owner.call("provider_add", {"recipient": PROVIDER})
    agent = entry.site.owner.call("agent_add", {"name": "ember", "model_provider": PROVIDER})
    entry.site.owner.call("purpose_add", {"purpose": PURPOSE})
    first, second = share(browser, agent["agent_id"], entry.site.d)
    assert asked() == []
    assert browser.send("POST", f"/api/v1/grants/{first}/revoke").status == 200
    wait_until(lambda: asked() == [{}])
    path = f"/api/v1/memories/{entry.site.d}"
    edit = {name: NEW[name] for name in ("kind", "title", "body")} | {"expected_version": 1}
    assert browser.send("PATCH", path, edit).status == 200
    wait_until(lambda: asked() == [{}, {}])
    assert browser.send("DELETE", path).status == 204
    wait_until(lambda: asked() == [{}, {}, {}])
    assert browser.refused("POST", f"/grants/grt_{0:032x}/revoke") == "not_found"
    stub.close()  # a revocation does not depend on Ember
    assert browser.send("POST", f"/api/v1/grants/{second}/revoke").status == 200
    assert len(asked()) == 3


def test_leaving_the_page_cancels_the_turn(
    entry: Entry, browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    stub.script = [("delta", {"text": "x"}), ("wait", {}), ("delta", {"text": "y"})]
    stream = browser.stream(stub_ember.CONVERSATION, "x")
    assert next(stream)[0] == "delta"
    began = time.monotonic()
    assert len(browser.all("/memories", c.MEMORIES)) == 2  # a turn blocks nothing else
    assert time.monotonic() - began < 5
    stream.close()
    assert stub.hung_up.wait(5)


def test_stopping_the_gateway_ends_running_turns(
    entry: Entry, browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    stub.script = [("delta", {"text": "x"}), ("wait", {})]
    stream = browser.stream(stub_ember.CONVERSATION, "x")
    next(stream)
    entry.stop()
    assert stub.hung_up.wait(5)
    stream.close()


def test_a_vanishing_ember_ends_the_stream_with_an_error(
    browser: c.Browser, stub: stub_ember.StubEmber
) -> None:
    stub.script = [("delta", {"text": "x"}), ("vanish", {})]
    events = list(browser.stream(stub_ember.CONVERSATION, "x"))
    assert [name for name, _ in events] == ["delta", "error"]
    assert events[-1][1]["code"] == "ember_unavailable"
    stub.close()
    assert browser.refused("GET", CHAT) == "ember_unavailable"
    assert browser.get("/status", c.STATUS)["ember"]["state"] == "unavailable"
    assert browser.all("/memories", c.MEMORIES)


def test_an_impostor_on_the_ember_socket_hears_nothing(tmp_path: Path) -> None:
    entry = Entry(Site(tmp_path), tmp_path)
    entry.start("--ember-uid", str(os.geteuid() + 1), "--model-missing")
    stub = stub_ember.StubEmber(entry.ember_socket)
    browser = entry.browser()
    assert browser.refused("POST", f"{CHAT}/messages", {"text": "x"}) == "ember_unavailable"
    assert stub.requests == []
    stub.close()


def test_a_missing_model_is_told_apart(tmp_path: Path) -> None:
    entry = Entry(Site(tmp_path), tmp_path)
    entry.start("--model-missing")
    stub = stub_ember.StubEmber(entry.ember_socket)
    stub.model = {"state": "unavailable", "name": "stub"}
    assert entry.browser().get("/status", c.STATUS)["model"]["state"] == "missing"
    stub.close()


def test_start_refuses_unsafe_state(tmp_path: Path) -> None:
    entry = Entry(Site(tmp_path), tmp_path)
    entry.state.chmod(0o755)
    refused = entry.spawn()
    assert "0700" in refused.communicate(timeout=20)[1] and refused.returncode == 1
    entry.state.chmod(0o700)
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        entry.port = taken.getsockname()[1]
        refused = entry.spawn()
        refused.communicate(timeout=20)
        assert refused.returncode == 1


def test_the_product_does_not_know_the_stub_or_the_fixture() -> None:
    root = Path(SRC).parent
    for folder in ("src", "isolation"):
        for file in (root / folder).rglob("*.py"):
            text = file.read_text()
            assert "web_fixture" not in text and "stub_ember" not in text, file
