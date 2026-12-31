from __future__ import annotations

import sqlite3
import threading
from dataclasses import replace

import pytest

from hearth import search, storage
from hearth.agent_service import AgentService
from hearth.errors import HearthError, StorageError
from hearth.owner_service import OwnerService
from hearth.storage import Database
from tests.conftest import (
    D_BODY,
    D_TITLE,
    P_BODY,
    PROVIDER,
    PURPOSE,
    SCOPE,
    decision,
    error_code,
)

NOWHERE = "mem_" + "0" * 32


# -- storage and identity -------------------------------------------------------


def test_only_token_hashes_are_stored(world):
    raw = world.path.read_bytes()
    for token in (world.owner_token, world.a_token, world.b_token):
        assert token.encode() not in raw
    assert world.path.stat().st_mode & 0o777 == 0o600


def test_refuses_shared_or_mismatched_database(world):
    world.path.chmod(0o644)
    assert error_code(world.read) == "unavailable"
    world.path.chmod(0o600)
    world.sql("PRAGMA user_version = 99")
    assert error_code(world.read) == "unavailable"
    with pytest.raises(StorageError):
        Database(world.path).migrate()


def test_create_never_overwrites(world):
    with pytest.raises(StorageError):
        Database(world.path).create()


def test_migration_backs_up_and_failure_changes_nothing(world, monkeypatch):
    real = storage._migrations()
    following = len(real) + 1
    broken = [*real, (following, "CREATE TABLE extra (x);\nINSERT INTO missing VALUES (1);\n")]
    monkeypatch.setattr(storage, "_migrations", lambda: broken)
    with pytest.raises(sqlite3.Error):
        Database(world.path).migrate()
    assert world.sql("PRAGMA user_version") == [(len(real),)]
    assert world.sql("SELECT name FROM sqlite_master WHERE name = 'extra'") == []

    working = [*real, (following, "CREATE TABLE extra (x);\n")]
    monkeypatch.setattr(storage, "_migrations", lambda: working)
    assert Database(world.path).migrate() == 1
    backups = sorted(world.path.parent.glob("*.bak"))
    assert len(backups) == 2 and all(item.stat().st_mode & 0o777 == 0o600 for item in backups)
    copy = sqlite3.connect(backups[-1])
    assert copy.execute("SELECT COUNT(*) FROM memories").fetchone() == (2,)
    copy.close()


def test_credentials_work_only_on_their_own_channel(world):
    as_owner = OwnerService(Database(world.path), world.a_token, clock=world.clock)
    assert error_code(as_owner.list_grants) == "unauthenticated"
    row = world.last_audit()
    assert (row["actor_id"], row["reason"]) == (world.a_id, "agent_credential_on_wrong_channel")
    as_agent = AgentService(Database(world.path), world.owner_token, clock=world.clock)
    assert error_code(as_agent.list_memories, purpose=PURPOSE) == "unauthenticated"
    unknown = AgentService(Database(world.path), "wrong", clock=world.clock)
    assert error_code(unknown.list_memories, purpose=PURPOSE) == "unauthenticated"
    assert world.last_audit()["reason"] == "credential_unknown"


def test_rotated_and_disabled_credentials_stop_working(world):
    world.grant()
    old = world.b
    world.b_token = world.owner.rotate_agent_credential(world.b_id)
    assert error_code(world.read, old) == "unauthenticated"
    assert world.read()["fields"] == {"body": D_BODY}
    world.owner.disable_agent(world.b_id)
    assert error_code(world.read) == "unauthenticated"


# -- memory and versions ----------------------------------------------------------


def test_old_claims_keep_their_provenance_and_agents_write_no_more(world):
    record = world.owner.get_memory(world.d)
    assert record["kind"] == "decision"
    assert record["assertion_status"] == "agent_claim"
    assert record["author"] == f"agent:{world.a_id}"
    for action in ("memory.add", "memory.update"):
        assert error_code(world.a.refuse_write, action) == "propose_instead"
        row = world.last_audit()
        assert (row["action"], row["reason"]) == (action, "direct_write_removed")
    assert world.owner.get_memory(world.d)["version"] == 1


def test_propose_scope_and_readability_are_enforced(world):
    assert error_code(world.a.propose_memory, scope="health", **decision()) == "forbidden"
    assert error_code(world.b.propose_memory, scope=SCOPE, **decision()) == "forbidden"
    update = {"base_version": 1, **decision()}
    # Not even for the one it once wrote itself: it cannot read it.
    others = {
        error_code(world.a.propose_update, memory_id=item, **update, purpose=PURPOSE)
        for item in (world.d, world.p, NOWHERE)
    }
    assert others == {"not_found"}


def test_stale_update_conflicts_and_changes_nothing(world):
    world.claim(world.d, body="v2")
    before = world.owner.history(world.d)
    stale = decision(body="lost")
    assert (
        error_code(world.owner.update_memory, memory_id=world.d, expected_version=1, **stale)
        == "version_conflict"
    )
    assert world.owner.history(world.d) == before
    assert [(row["version"], row["assertion_status"]) for row in before] == [
        (1, "superseded"),
        (2, "agent_claim"),
    ]


def test_an_old_claim_does_not_displace_a_confirmed_version(world):
    world.owner.set_assertion(world.d, 1, "user_confirmed")
    world.claim(world.d, body="v2")
    states = [row["assertion_status"] for row in world.owner.history(world.d)]
    assert states == ["user_confirmed", "agent_claim"]
    world.owner.set_assertion(world.d, 2, "user_confirmed")
    states = [row["assertion_status"] for row in world.owner.history(world.d)]
    assert states == ["superseded", "user_confirmed"]


def test_late_confirmation_restores_an_older_version(world):
    world.claim(world.d, body="v2")
    world.owner.set_assertion(world.d, 1, "user_confirmed")
    states = [row["assertion_status"] for row in world.owner.history(world.d)]
    assert states == ["user_confirmed", "agent_claim"]


def test_versions_are_immutable_in_the_database(world):
    with pytest.raises(sqlite3.IntegrityError):
        world.sql("UPDATE memory_versions SET body = 'x'")


# -- grants and reads ---------------------------------------------------------------


def test_denied_and_missing_records_look_the_same(world):
    seen = []
    for memory_id in (world.d, world.p, NOWHERE):
        with pytest.raises(HearthError) as caught:
            world.read(memory_id=memory_id)
        value = caught.value.as_dict()
        value.pop("request_id")
        seen.append(value)
    assert seen[0] == seen[1] == seen[2]


def test_writer_has_no_implicit_read(world):
    assert error_code(world.read, world.a) == "not_found"


def test_granted_fields_and_version_only(world):
    world.grant(fields=["body"])
    assert world.read()["fields"] == {"body": D_BODY}
    row = world.last_audit()
    assert (row["actor_id"], row["memory_id"], row["version"]) == (world.b_id, world.d, 1)
    assert (row["purpose"], row["recipient"]) == (PURPOSE, f"agent:{world.b_id}")
    assert (row["result"], row["reason"]) == ("released", "grant_valid")
    assert error_code(world.read, fields=["body", "title"]) == "not_found"
    assert world.last_audit()["reason"] == "field_not_granted"


def test_new_version_is_not_covered_and_not_hinted(world):
    world.grant(fields=["body", "assertion_status"])
    before = world.read(fields=["body", "assertion_status"])["fields"]
    world.claim(world.d, body="v2 decision")
    assert error_code(world.read, version=2) == "not_found"
    assert world.last_audit()["reason"] == "version_not_granted"
    assert world.read(fields=["body", "assertion_status"])["fields"] == before
    items = world.b.search_memories(query="decision", purpose=PURPOSE)["items"]
    assert [item["version"] for item in items] == [1]


def test_purpose_must_match(world):
    world.owner.add_purpose("other")
    world.grant()
    assert error_code(world.read, purpose="other") == "not_found"
    assert world.last_audit()["reason"] == "purpose_mismatch"
    assert error_code(world.read, purpose="never registered") == "not_found"
    row = world.last_audit()
    assert (row["reason"], row["purpose"]) == ("purpose_unregistered", None)


def test_expiry(world):
    world.grant(duration_seconds=60)
    world.clock.advance(59)
    prepared = world.b.prepare_read(memory_id=world.d, version=1, fields=["body"], purpose=PURPOSE)
    world.clock.advance(1)
    assert error_code(world.b.deliver, prepared) == "not_found"
    assert world.last_audit()["reason"] == "grant_expired"
    assert world.b.list_memories(purpose=PURPOSE)["total"] == 0


def test_revocation_is_checked_at_the_delivery_gate(world):
    grant = world.grant()
    prepared = world.b.prepare_read(memory_id=world.d, version=1, fields=["body"], purpose=PURPOSE)
    assert D_BODY not in repr(prepared)
    epoch = world.sql("SELECT grant_epoch FROM agents WHERE agent_id = ?", world.b_id)
    world.owner.revoke_grant(grant)
    assert world.sql("SELECT grant_epoch FROM agents WHERE agent_id = ?", world.b_id) > epoch
    for _ in range(2):  # a retry is refused as well
        assert error_code(world.b.deliver, prepared) == "not_found"
        assert world.last_audit()["reason"] == "grant_revoked"
    world.grant()  # approving again does not revive the old retrieval
    assert error_code(world.b.deliver, prepared) == "not_found"
    assert world.last_audit()["reason"] == "grant_epoch_changed"
    world.owner.revoke_grant(grant)  # idempotent
    with pytest.raises(sqlite3.IntegrityError):
        world.sql("UPDATE grants SET state = 'active' WHERE grant_id = ?", grant)


def test_prepared_delivery_cannot_be_altered_or_borrowed(world):
    world.grant(fields=["body"])
    prepared = world.b.prepare_read(memory_id=world.d, version=1, fields=["body"], purpose=PURPOSE)
    assert error_code(world.a.deliver, prepared) == "not_found"
    assert world.last_audit()["reason"] == "prepared_for_other_agent"
    for changes in ({"fields": ("title",)}, {"memory_id": world.p}, {"purpose": "other"}):
        assert error_code(world.b.deliver, replace(prepared, **changes)) == "not_found"


def test_concurrent_revocation_never_loses(world):
    """Once revoke_grant returns, no later delivery may succeed."""
    grant = world.grant()
    revoked = threading.Event()
    violations = []

    def reader() -> None:
        for _ in range(60):
            after = revoked.is_set()
            try:
                world.read()
            except HearthError as error:
                assert error.code == "not_found"
            else:
                if after:
                    violations.append("released after revocation")

    threads = [threading.Thread(target=reader) for _ in range(3)]
    for thread in threads:
        thread.start()
    world.owner.revoke_grant(grant)
    revoked.set()
    for thread in threads:
        thread.join()
    assert violations == []
    assert error_code(world.read) == "not_found"


# -- disclosure and recipients ----------------------------------------------------------


def disclose(world, recipient, **changes):
    values = {"memory_id": world.d, "version": 1, "fields": ["body"], "purpose": PURPOSE}
    b = world.b
    return b.deliver(b.prepare_disclosure(**{**values, **changes}, recipient=recipient))


def test_reading_alone_gives_nothing_and_does_not_permit_disclosing(world):
    world.owner.add_provider("provider:acme")
    world.owner.add_provider("provider:other")
    world.grant_one()
    assert error_code(world.read) == "not_found"
    assert world.last_audit()["reason"] == "provider_not_approved"
    assert error_code(disclose, world, PROVIDER) == "not_found"
    world.grant_one(action="disclose", recipient=PROVIDER)
    assert world.read()
    assert error_code(disclose, world, "provider:acme") == "not_found"
    assert world.last_audit()["reason"] == "no_disclose_grant"
    world.grant_one(action="disclose", recipient="provider:acme", fields=["body"])
    assert disclose(world, "provider:acme")["fields"] == {"body": D_BODY}
    assert error_code(disclose, world, "provider:acme", fields=["title"]) == "not_found"
    assert error_code(disclose, world, "provider:other") == "not_found"
    assert error_code(disclose, world, "provider:unregistered") == "not_found"
    assert world.last_audit()["recipient"] is None


def test_disclosing_alone_does_not_permit_reading(world):
    world.owner.add_provider("provider:acme")
    for recipient in (PROVIDER, "provider:acme"):
        world.grant_one(action="disclose", recipient=recipient)
    assert error_code(world.read) == "not_found"
    for recipient in (PROVIDER, "provider:acme"):
        assert error_code(disclose, world, recipient) == "not_found"


def test_model_provider_behind_the_agent_needs_its_own_approval(world):
    world.owner.add_provider("provider:acme")
    world.owner.add_provider("provider:other")
    world.grant()
    world.owner.set_model_provider(world.b_id, "provider:acme")
    assert error_code(world.read) == "not_found"
    assert world.last_audit()["reason"] == "approved_for_earlier_recipient"
    assert world.b.search_memories(query="decision", purpose=PURPOSE)["total"] == 0
    world.grant_one(action="disclose", recipient="provider:acme", fields=["body"])
    assert error_code(world.read) == "not_found"  # the read grant was for the earlier one
    world.grant_one()
    assert world.read()["fields"] == {"body": D_BODY}
    assert error_code(world.read, fields=["title"]) == "not_found"
    world.owner.set_model_provider(world.b_id, "provider:other")
    assert error_code(world.read) == "not_found"
    world.owner.set_model_provider(world.b_id, "unknown")
    assert error_code(world.read) == "not_found"


def test_disclosing_to_an_agent_covers_the_provider_behind_it(world):
    world.owner.add_provider("provider:acme")
    third = world.owner.register_agent(name="agent-c", model_provider="provider:acme")
    recipient = f"agent:{third['agent_id']}"
    world.grant()
    world.grant_one(action="disclose", recipient=recipient)
    assert error_code(disclose, world, recipient) == "not_found"
    world.grant_one(action="disclose", recipient="provider:acme")
    assert disclose(world, recipient)["recipient"] == recipient


# -- approvals ------------------------------------------------------------------------------


def test_agent_service_offers_no_approval_methods():
    public = {name for name in dir(AgentService) if not name.startswith("_")}
    assert public == {
        "propose_memory", "propose_update", "refuse_write", "profile",
        "prepare_read", "prepare_disclosure", "deliver",
        "search_memories", "list_memories", "request_access", "reject", "check",
        "principal_kind",
    }  # fmt: skip


def test_request_grants_nothing_and_cannot_delegate(world):
    ask = {"version": 1, "fields": ["body"], "purpose": PURPOSE}
    world.owner.set_requesting(world.a_id, True)
    world.owner.set_requesting(world.b_id, True)
    replies = [world.b.request_access(memory_id=item, **ask) for item in (world.d, NOWHERE)]
    assert replies[0].keys() == replies[1].keys()
    assert {reply["status"] for reply in replies} == {"recorded"}
    assert error_code(world.read) == "not_found"
    other = f"agent:{world.b_id}"
    assert (
        error_code(world.a.request_access, memory_id=world.d, recipient=other, **ask) == "forbidden"
    )
    assert world.last_audit()["reason"] == "agent_cannot_delegate"

    proposal = world.owner.proposal_from_request(replies[0]["access_request_id"])
    preview = world.owner.preview_grant(proposal)
    assert preview.content == {"body": D_BODY}
    assert preview.recipient_chain[0]["recipient"] == other
    assert preview.still_needed == ["disclose"]
    world.owner.approve_grant(preview)
    assert error_code(world.owner.approve_grant, preview) == "not_found"
    assert error_code(world.read) == "not_found"
    world.grant_one(action="disclose", recipient=PROVIDER)
    assert world.read()["fields"] == {"body": D_BODY}
    missing = world.owner.proposal_from_request(replies[1]["access_request_id"])
    assert error_code(world.owner.preview_grant, missing) == "not_found"
    world.owner.deny_access_request(replies[1]["access_request_id"])
    assert world.owner.list_access_requests() == []


def test_approval_is_bound_to_what_was_shown(world):
    preview = world.owner.preview_grant(
        world.owner.propose(
            agent_id=world.b_id, memory_id=world.d, version=1, fields=["body"],
            purpose=PURPOSE, duration_seconds=60,
        )
    )  # fmt: skip
    widened = replace(preview, proposal=replace(preview.proposal, fields=("title", "body")))
    assert error_code(world.owner.approve_grant, widened) == "conflict"
    world.claim(world.d, body="v2")
    assert error_code(world.owner.approve_grant, preview) == "conflict"
    assert world.owner.list_grants() == []


def test_read_grant_must_name_the_agent_as_recipient(world):
    assert error_code(world.grant, recipient=f"agent:{world.a_id}") == "invalid_request"


# -- search ---------------------------------------------------------------------------------


def test_chinese_short_queries(world):
    # "Storage plan", "The project decided to use local storage"; and one that is not shared:
    # "Private decision", "Private decision: synthetic secret content".
    shared = world.claim(
        title="\u5b58\u50a8\u65b9\u6848",
        body="\u9879\u76ee\u51b3\u5b9a\u91c7\u7528\u672c\u5730\u5b58\u50a8",
    )
    world.owner.add_memory(
        scope=SCOPE, kind="decision", title="\u79c1\u4eba\u51b3\u5b9a",
        body="\u79c1\u4eba\u51b3\u5b9a\uff1a\u5408\u6210\u7684\u79d8\u5bc6\u5185\u5bb9",
    )  # fmt: skip
    world.grant(shared)
    # "decide", "store" (one sign), "local storage", "project storage", "use"
    for query in (
        "\u51b3\u5b9a", "\u5b58", "\u672c\u5730\u5b58\u50a8", "\u9879\u76ee \u5b58\u50a8",
        "\u91c7\u7528",
    ):  # fmt: skip
        result = world.b.search_memories(query=query, purpose=PURPOSE)
        assert [item["memory_id"] for item in result["items"]] == [shared], query
        assert "\u79d8\u5bc6" not in str(result)
    # "secret", "private" (one sign), "does not exist"
    for query in ("\u79d8\u5bc6", "\u79c1", "\u4e0d\u5b58\u5728"):
        assert world.b.search_memories(query=query, purpose=PURPOSE)["total"] == 0
    # In part: "local" is there, "cloud" is not.
    result = world.b.search_memories(
        query="\u672c\u5730 \u4e91\u7aef", purpose=PURPOSE, match="any"
    )
    assert [(item["memory_id"], item["lacks"]) for item in result["items"]] == [
        (shared, ["\u4e91\u7aef"])
    ]


def test_normalization_and_snippets():
    # Full-width letters; then Chinese, counted in signs: "before", "decide", "after", "short".
    assert search.match_score(search.query_terms("\uff21\uff30\uff29"), None, "the api key") == 0
    assert search.match_score(search.query_terms("Api"), "\uff21\uff30\uff29", None) == 1
    before, word, after = "\u524d", "\u51b3\u5b9a", "\u540e"
    body = before * 100 + word + after * 100
    assert search.snippet([word], body) == "…" + before * 40 + word + after * 40 + "…"
    assert search.snippet([], "\u77ed") == "\u77ed"


def test_search_does_not_match_fields_that_were_not_granted(world):
    world.grant(fields=["title"])
    assert world.b.search_memories(query="local", purpose=PURPOSE)["total"] == 0
    item = world.b.search_memories(query="storage", purpose=PURPOSE)["items"][0]
    assert item["fields"] == {"title": D_TITLE}


def test_private_record_changes_nothing_b_can_see(world):
    for number in range(4):
        world.grant(world.claim(title=f"Decision {number}"))
        world.clock.advance(1)

    def observe() -> list:
        seen = []
        for call, extra in (
            (world.b.search_memories, {"query": "decision"}),
            (world.b.search_memories, {"query": "secret"}),
            (world.b.list_memories, {}),
        ):
            cursor = None
            while True:
                page = call(purpose=PURPOSE, limit=2, cursor=cursor, **extra)
                page.pop("request_id")
                seen.append(page)
                cursor = page["next_cursor"]
                if cursor is None:
                    break
        seen.append(error_code(world.read, memory_id=world.p))
        return seen

    present = observe()
    assert [page["total"] for page in present[:-1]] == [4, 4, 0, 4, 4]
    world.owner.delete_memory(world.p)
    assert observe() == present


def test_cursor_is_bound_to_query_and_result_set(world):
    grants = []
    for _ in range(3):
        grants.append(world.grant(world.claim()))
    cursor = world.b.search_memories(query="decision", purpose=PURPOSE, limit=1)["next_cursor"]
    assert (
        error_code(world.b.search_memories, query="local", purpose=PURPOSE, cursor=cursor)
        == "invalid_request"
    )
    world.owner.revoke_grant(grants[0])
    assert (
        error_code(world.b.search_memories, query="decision", purpose=PURPOSE, cursor=cursor)
        == "invalid_request"
    )
    assert (
        error_code(world.b.search_memories, query="decision", purpose=PURPOSE, cursor="!")
        == "invalid_request"
    )


# -- audit and failure ------------------------------------------------------------------------


def test_audit_never_holds_content_queries_or_credentials(world):
    world.grant()
    world.read()
    world.b.search_memories(query="Project decision", purpose=PURPOSE)
    # A purpose has to be ASCII. The Chinese says "secret".
    error_code(world.b.search_memories, query="secret content", purpose="\u79d8\u5bc6 purpose")
    assert world.b.search_memories(query="x", purpose="leaked words")["total"] == 0
    error_code(world.read, memory_id="secret content")
    dump = str(world.sql("SELECT * FROM audit_events"))
    words = ("Project decision", "secret", "\u79d8\u5bc6", "leaked words")
    for text in (D_BODY, D_TITLE, P_BODY, *words):
        assert text not in dump
    for token in (world.owner_token, world.a_token, world.b_token):
        assert token not in dump
    for statement in ("UPDATE audit_events SET reason = 'x'", "DELETE FROM audit_events"):
        with pytest.raises(sqlite3.IntegrityError):
            world.sql(statement)


@pytest.mark.parametrize("table", ["audit_events", "grants", "purposes"])
def test_reads_fail_closed_without_policy_or_audit(world, table):
    world.grant()
    prepared = world.b.prepare_read(memory_id=world.d, version=1, fields=["body"], purpose=PURPOSE)
    world.sql(f"ALTER TABLE {table} RENAME TO broken")
    assert error_code(world.b.deliver, prepared) == "unavailable"
    assert error_code(world.read) == "unavailable"
    assert error_code(world.b.search_memories, query="decision", purpose=PURPOSE) == "unavailable"


def test_domain_change_rolls_back_when_audit_fails(world):
    grant = world.grant()
    world.sql(
        "CREATE TRIGGER audit_full BEFORE INSERT ON audit_events"
        " BEGIN SELECT RAISE(ABORT, 'full'); END"
    )
    assert error_code(world.owner.revoke_grant, grant) == "unavailable"
    assert (
        error_code(world.owner.update_memory, memory_id=world.d, expected_version=1, **decision())
        == "unavailable"
    )
    world.sql("DROP TRIGGER audit_full")
    assert world.owner.list_grants()[0]["state"] == "active"
    assert world.owner.get_memory(world.d)["version"] == 1


def test_delete_removes_content_history_and_access(world):
    world.claim(world.d, body="A second version, unique text")
    world.grant()
    prepared = world.b.prepare_read(memory_id=world.d, version=1, fields=["body"], purpose=PURPOSE)
    world.owner.delete_memory(world.d)
    assert error_code(world.b.deliver, prepared) == "not_found"
    assert world.last_audit()["reason"] == "object_deleted"
    assert world.b.list_memories(purpose=PURPOSE)["total"] == 0
    assert error_code(world.owner.get_memory, world.d) == "not_found"
    raw = world.path.read_bytes()
    assert D_BODY.encode() not in raw and b"A second version, unique text" not in raw
    assert world.sql("SELECT kind, value FROM tombstones") == [("memory", world.d)]
