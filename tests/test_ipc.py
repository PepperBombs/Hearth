"""The IPC contract, against a real core process over its real sockets."""

from __future__ import annotations

import os
import random
import select
import socket
import threading
import time
from pathlib import Path

import pytest

from hearth.errors import HearthError
from hearth.methods import AGENT_METHODS, OWNER_METHODS, REMOVED_WRITES
from hearth.protocol import MAX_FRAME_BYTES, encode_frame, handshake, request
from hearth.wire import Disconnected, Wire
from tests.conftest import error_code
from tests.harness import (
    Site,
    blocked_database,
    execute,
    header,
    send_descriptors,
    stored,
    table,
    wait_until,
)

MISSING = "mem_" + "f" * 32
# One response may hold the gate for the agent write limit; the rest is margin.
REVOCATION_BOUND_SECONDS = 2.5


@pytest.fixture
def site(tmp_path: Path) -> Site:
    return Site(tmp_path)


def exchange(wire: Wire, method: str, params: dict, **extra: object) -> dict:
    wire.send({**request("x", method, params), **extra}, 5)
    return wire.receive(10)


def ended(wire: Wire) -> bool:
    try:
        wire.receive(8)
    except (Disconnected, ConnectionError):
        return True
    return False


# -- channels and identity -------------------------------------------------------------


def test_methods_and_credentials_work_only_on_their_own_socket(site: Site):
    assert len(AGENT_METHODS) == 8
    agent, owner = (
        site.raw("agent", site.b_token),
        site.raw("owner", site.owner_file.read_text()[:-1]),
    )
    for method in sorted(OWNER_METHODS.keys() - AGENT_METHODS.keys()):
        reply = exchange(agent, method, {})
        code = "propose_instead" if method in REMOVED_WRITES else "forbidden"
        assert (reply["ok"], reply["error"]["code"]) == (False, code), method
    for method in sorted(AGENT_METHODS.keys() - OWNER_METHODS.keys()):
        assert exchange(owner, method, {})["error"]["code"] == "forbidden", method
    # Shared names keep the meaning of their own channel: the agent gets no owner access.
    reply = exchange(agent, "memory_get", {"memory_id": site.p})
    assert reply["error"]["code"] == "invalid_request"
    owner_id = table(site.db, "owners")[0]["owner_id"]
    assert (site.b_id, "tool.call", "denied", "tool_not_available") in site.reasons()
    assert (owner_id, "owner.call", "denied", "tool_not_available") in site.reasons()

    token = site.owner_file.read_text().strip()
    for channel, wrong, reason in (
        ("agent", token, (owner_id, "owner_credential_on_wrong_channel")),
        ("owner", site.a_token, (site.a_id, "agent_credential_on_wrong_channel")),
        ("agent", "wrong", (None, "credential_unknown")),
    ):
        wire = site.raw(channel)  # type: ignore[arg-type]
        wire.send(handshake(wrong), 5)
        reply = wire.receive(5)
        assert (reply["id"], reply["error"]["code"]) == ("", "unauthenticated")
        assert ended(wire)
        assert (reason[0], "session.start", "denied", reason[1]) in site.reasons()


def test_claimed_identities_are_refused(site: Site):
    site.grant()
    for name in ("agent_id", "identity", "credential", "channel", "owner"):
        wire = site.raw("agent", site.a_token)
        reply = exchange(wire, "memory_get", site.read(**{name: site.b_id}))
        assert reply["error"]["code"] == "invalid_request"
        reply = exchange(wire, "memory_get", site.read(), **{name: site.b_id})
        assert (reply["id"], reply["error"]["code"]) == ("x", "invalid_request")
        assert ended(wire)
        opening = site.raw("agent")
        opening.send({**handshake(site.a_token), name if name != "credential" else "uid": "x"}, 5)
        assert opening.receive(5)["error"]["code"] == "invalid_request"
    assert (site.a_id, "tool.call", "denied", "unexpected_request_field") in site.reasons()


def test_credentials_are_rechecked_on_a_live_connection(site: Site):
    site.grant()
    assert site.b.call("memory_get", site.read())["fields"] == {"body": site.BODY}
    old = site.raw("agent", site.b_token)
    token = site.owner.call("agent_rotate", {"agent_id": site.b_id})["token"]
    assert exchange(old, "memory_get", site.read())["error"]["code"] == "unauthenticated"
    assert ended(old)
    for _ in range(2):  # live, then with a new handshake
        assert error_code(site.b.call, "memory_get", site.read()) == "unauthenticated"
    renewed = site.client("agent", token)
    assert renewed.call("memory_get", site.read())["fields"] == {"body": site.BODY}
    site.owner.call("agent_disable", {"agent_id": site.b_id})
    for _ in range(2):
        assert error_code(renewed.call, "memory_get", site.read()) == "unauthenticated"
    assert error_code(renewed.call, "no_such_tool", {}) == "unauthenticated"


# -- frames ------------------------------------------------------------------------------


@pytest.mark.parametrize("channel", ["agent", "owner"])
def test_bad_frames_end_only_their_own_connection(site: Site, channel):
    token = site.b_token if channel == "agent" else site.owner_file.read_text().strip()
    bystander = site.raw(channel, token)
    good = encode_frame(request("x", "memory_search", {"query": "x", "purpose": "p"}))
    bad = {
        "oversized": header(MAX_FRAME_BYTES + 1) + b"x" * 100,
        "huge": b"\xff\xff\xff\xff",
        "empty": header(0),
        "not json": header(4) + b"{{{{",
        "not utf-8": header(2) + b"\xff\xfe",
        "not an object": header(2) + b"[]",
        "nan": header(9) + b'{"a":NaN}',
        "duplicate": header(13) + b'{"a":1,"a":2}',
        "nested": header(200_000) + b"[" * 200_000,
        "no id": encode_frame({"method": "memory_list", "params": {}}),
        "params": encode_frame({"id": "x", "method": "memory_list", "params": []}),
    }
    for name, data in bad.items():
        for authenticated in (True, False):
            wire = site.raw(channel, token if authenticated else None)
            wire.sock.sendall(data)
            reply = wire.receive(5)
            assert reply["error"]["code"] == "invalid_request", name
            assert ended(wire), name
    for data in (good[:2], good[:-1], b""):  # hang up part-way
        wire = site.raw(channel, token)
        wire.sock.sendall(data)
        wire.close()
    assert "id" in exchange(bystander, "memory_search", {"query": "x"})
    assert site.a.call("memory_propose", site.memory())["status"] == "waits_for_owner"


def test_slow_frames_time_out_alone(site: Site):
    slow = [site.raw("agent", site.b_token), site.raw("agent"), site.raw("agent")]
    slow[0].sock.sendall(header(1000) + b"{")
    slow[1].sock.sendall(header(1000) + b"{")
    started = time.monotonic()  # the third never says anything
    idle = site.raw("agent", site.b_token)
    while time.monotonic() - started < 2:
        assert site.a.call("memory_list", {"purpose": site.PURPOSE})["total"] == 0
    slow[0].sock.sendall(b" ")  # trickling does not extend the limit
    for wire in slow:
        assert wire.receive(8)["error"]["code"] == "invalid_request"
        assert ended(wire)
        assert 4.5 < time.monotonic() - started < 8
    assert (site.b_id, "tool.call", "denied", "frame_timeout") in site.reasons()
    assert (None, "session.start", "denied", "handshake_timeout") in site.reasons()
    # Being idle between requests is allowed.
    assert exchange(idle, "memory_list", {"purpose": site.PURPOSE})["ok"] is True


def test_connections_are_limited_per_agent_and_per_socket(site: Site):
    held = [site.raw("agent", site.b_token) for _ in range(8)]
    ninth = site.raw("agent")
    ninth.send(handshake(site.b_token), 5)
    assert ninth.receive(5)["error"]["code"] == "limit_exceeded"
    assert site.a.call("memory_propose", site.memory())["status"] == "waits_for_owner"
    held += [site.raw("agent") for _ in range(40)]  # fills the agent socket
    assert len(site.owner.call("agent_list", {})["items"]) == 2  # the owner still gets in
    for wire in held:
        wire.close()
    wait_until(lambda: _can_connect(site))


def test_unauthenticated_connections_are_limited_per_user(site: Site):
    """One user cannot fill the agent socket without a credential."""
    site.b.call("memory_list", {"purpose": site.PURPOSE})
    held = [site.raw("agent") for _ in range(8)]
    surplus = site.raw("agent")
    with pytest.raises((Disconnected, OSError)):
        surplus.send(handshake(site.a_token), 5)
        surplus.receive(2)
    # Authenticated connections do not count, and a freed place can be used again.
    assert site.b.call("memory_list", {"purpose": site.PURPOSE})["total"] == 0
    held.pop().close()
    wait_until(lambda: _can_connect(site))
    for wire in held:
        wire.close()


def _can_connect(site: Site) -> bool:
    client = site.client("agent", site.b_token)
    try:
        client.connect()
    except HearthError:
        return False
    client.close()
    return True


# -- descriptors ---------------------------------------------------------------------------


def test_descriptors_are_refused_and_never_leak(site: Site, tmp_path: Path):
    token = site.owner_file.read_text().strip()
    folder, bundle = tmp_path / "notes", tmp_path / "out.zip"
    folder.mkdir()
    terms = {"root_label": "notes", "path": str(folder), "scope": site.SCOPE, "kind": "fact"}
    site.owner.call("source_authorize", terms)
    bundle.touch(0o600)
    os.mkfifo(tmp_path / "fifo")
    opened = {
        "folder": os.open(folder, os.O_RDONLY),
        "file": os.open(bundle, os.O_RDWR),
        "fifo": os.open(tmp_path / "fifo", os.O_RDWR),
        "device": os.open("/dev/null", os.O_RDWR),
        "socket": socket.socket(socket.AF_UNIX).detach(),
    }
    fd = opened["file"]
    label = {"root_label": "notes"}
    before = site.core.descriptors()
    data = stored(site.db)

    for count in (1, 2, 3, 40):  # more than two truncates the ancillary data
        for authenticated in (True, False):
            wire = site.raw("agent", site.b_token if authenticated else None)
            message = request("x", "memory_list", {}) if authenticated else handshake(site.b_token)
            send_descriptors(wire, message, [fd] * count)
            expected = "forbidden" if authenticated else "invalid_request"
            assert wire.receive(5)["error"]["code"] == expected
            assert ended(wire)
            wire = site.raw("owner", token if authenticated else None)
            message = request("x", "bundle_export", {}) if authenticated else handshake(token)
            if count > 1 or not authenticated:
                send_descriptors(wire, message, [fd] * count)
                assert wire.receive(5)["error"]["code"] in ("forbidden", "invalid_request")
                assert ended(wire)
            wire.close()
    # One in each part of the same frame is still two.
    wire = site.raw("owner", token)
    frame = encode_frame(request("x", "bundle_export", {}))
    for part in (frame[:6], frame[6:]):
        socket.send_fds(wire.sock, [part], [fd])
    assert wire.receive(5)["error"]["code"] == "forbidden"

    wire = site.raw("owner", token)
    for method, params in (
        ("bundle_export", {}),
        ("bundle_import", {}),
        ("markdown_import", label),
    ):
        assert exchange(wire, method, params)["error"]["code"] == "invalid_request"  # none sent
        for kind, descriptor in opened.items():
            if kind == ("folder" if method == "markdown_import" else "file"):
                continue
            send_descriptors(wire, request("x", method, params), [descriptor])
            assert wire.receive(5)["error"]["code"] == "invalid_request", (method, kind)
    for method, params in (("grant_list", {}), ("source_path", label), ("nothing", {})):
        send_descriptors(wire, request("x", method, params), [fd])
        assert wire.receive(5)["ok"] is False
    assert stored(site.db) == data and bundle.stat().st_size == 0

    site.owner.call("bundle_export", {}, descriptor=fd)  # success closes its copy too
    assert error_code(site.owner.call, "bundle_export", {}, descriptor=fd) == "invalid_bundle"
    site.owner.call("bundle_import", {}, descriptor=fd)
    site.owner.call("markdown_import", label, descriptor=opened["folder"])
    wire.close()
    for descriptor in opened.values():
        os.close(descriptor)
    wait_until(lambda: site.core.descriptors() <= before)
    links = [os.readlink(item) for item in _links(site.core.pid)]
    assert not [link for link in links if str(tmp_path / "out") in link or link == str(folder)]
    owner_id = table(site.db, "owners")[0]["owner_id"]
    for actor, action in ((site.b_id, "tool.call"), (owner_id, "owner.call")):
        assert (actor, action, "denied", "descriptor_not_allowed") in site.reasons()


def _links(pid: int) -> list[Path]:
    return list(Path(f"/proc/{pid}/fd").iterdir())


# -- authorization over the sockets ------------------------------------------------------------


def test_grant_terms_are_enforced_in_the_core(site: Site):
    site.owner.call("purpose_add", {"purpose": "other"})
    site.owner.call("provider_add", {"recipient": "provider:acme"})
    get = site.b.call
    assert error_code(get, "memory_get", site.read()) == "not_found"
    site.grant_one()
    assert error_code(get, "memory_get", site.read()) == "not_found"  # reading alone
    site.grant_one(action="disclose", recipient=site.PROVIDER)
    assert get("memory_get", site.read())["fields"] == {"body": site.BODY}
    for changes in (
        {"purpose": "other"}, {"purpose": "never registered"}, {"fields": ["title"]},
        {"fields": ["body", "title"]}, {"version": 2}, {"memory_id": site.p},
        {"memory_id": MISSING},
    ):  # fmt: skip
        assert error_code(get, "memory_get", site.read(**changes)) == "not_found", changes
    to_provider = site.read(recipient="provider:acme")
    assert error_code(get, "memory_disclose", to_provider) == "not_found"
    site.grant_one(action="disclose", recipient="provider:acme")
    assert get("memory_disclose", to_provider)["recipient"] == "provider:acme"
    to_agent = site.read(recipient=f"agent:{site.a_id}")
    assert error_code(get, "memory_disclose", to_agent) == "not_found"
    assert error_code(site.a.call, "memory_get", site.read()) == "not_found"  # writer, no grant

    site.claim(site.d, body="v2")
    assert error_code(get, "memory_get", site.read(version=2)) == "not_found"
    assert get("memory_get", site.read())["version"] == 1

    provider = {"agent_id": site.b_id, "model_provider": "unknown"}
    site.owner.call("agent_provider", provider)
    assert error_code(get, "memory_get", site.read()) == "not_found"
    site.owner.call("agent_provider", {**provider, "model_provider": "provider:acme"})
    # The disclose grant names this recipient, but it is from before the declaration.
    assert error_code(get, "memory_get", site.read()) == "not_found"
    site.grant_one()
    assert error_code(get, "memory_get", site.read()) == "not_found"
    site.grant_one(action="disclose", recipient="provider:acme")
    assert get("memory_get", site.read())["version"] == 1
    site.owner.call("agent_provider", {**provider, "model_provider": "none"})
    assert error_code(get, "memory_get", site.read()) == "not_found"
    site.owner.call("agent_provider", {**provider, "model_provider": site.PROVIDER})

    site.grant(fields=["title"], duration_seconds=1)
    assert get("memory_get", site.read(fields=["title"]))
    time.sleep(1.1)
    assert error_code(get, "memory_get", site.read(fields=["title"])) == "not_found"


def test_private_record_changes_nothing_another_agent_sees(site: Site):
    for number in range(4):
        made = site.claim(title=f"Decision {number}")
        site.grant(memory_id=made, fields=["title", "body"])

    def observe() -> list[object]:
        seen: list[object] = []
        for method, extra in (
            ("memory_search", {"query": "decision"}), ("memory_search", {"query": "secret"}),
            ("memory_list", {}),
        ):  # fmt: skip
            cursor: dict[str, str] = {}
            while True:
                params = {"purpose": site.PURPOSE, "limit": 3, **extra, **cursor}
                page = site.b.call(method, params)
                page.pop("request_id")
                seen.append(page)
                if page["next_cursor"] is None:
                    break
                cursor = {"cursor": page["next_cursor"]}
        for memory_id in (site.p, MISSING):
            with pytest.raises(HearthError) as caught:
                site.b.call("memory_get", site.read(memory_id=memory_id))
            seen.append((caught.value.code, caught.value.message))
        assert seen[-1] == seen[-2]
        return seen

    present = observe()
    site.owner.call("memory_delete", {"memory_id": site.p})
    assert observe() == present
    other = site.memory(title="Another private decision", body="Synthetic secret content")
    site.owner.call("memory_add", other)
    assert observe() == present


# -- revocation -----------------------------------------------------------------------------------


def test_revocation_is_prompt_and_final_under_load(site: Site):
    """Two bridges read as fast as they can while the owner revokes."""
    stop, revoked = threading.Event(), threading.Event()
    late: list[str] = []
    served = [0, 0]

    def reader(index: int) -> None:
        client = site.client("agent", site.b_token)
        while not stop.is_set():
            after = revoked.is_set()
            try:
                client.call("memory_get", site.read())
            except HearthError as error:
                assert error.code == "not_found"
            else:
                served[index] += 1
                if after:
                    late.append("read succeeded after the revocation returned")

    delays = []
    for _ in range(5):
        stop.clear()
        revoked.clear()
        grant = site.grant()
        threads = [threading.Thread(target=reader, args=(index,)) for index in range(2)]
        for thread in threads:
            thread.start()
        time.sleep(0.3)
        started = time.monotonic()
        site.owner.call("grant_revoke", {"grant_id": grant})
        delays.append(time.monotonic() - started)
        revoked.set()
        time.sleep(0.1)
        stop.set()
        for thread in threads:
            thread.join()
    assert late == [] and min(served) > 0
    print(f"revocation under load: max {max(delays):.3f} s, reads served {served}")
    assert max(delays) < REVOCATION_BOUND_SECONDS
    old, new = site.b, site.client("agent", site.b_token)
    for client in (old, new):
        assert error_code(client.call, "memory_get", site.read()) == "not_found"


def test_no_content_is_written_after_a_revocation_returns(site: Site):
    """Anything a racing request still receives was already in its socket by then."""
    wire = site.raw("agent", site.b_token)
    outcomes = []
    for number in range(40):
        grant = site.grant()
        wire.send(request("x", "memory_get", site.read()), 5)
        time.sleep(random.uniform(0, 0.02) if number % 4 else 0)
        site.owner.call("grant_revoke", {"grant_id": grant})
        already_there = bool(select.select([wire.sock], [], [], 0)[0])
        reply = wire.receive(5)
        outcomes.append(reply["ok"])
        assert already_there or not reply["ok"]
    assert True in outcomes
    print(f"racing reads: {outcomes.count(True)} released, {outcomes.count(False)} refused")


def test_an_agent_that_stops_reading_cannot_hold_up_revocation(site: Site):
    big = site.claim(body="😀" * 65_536)
    grant = site.grant(memory_id=big)
    stuck = site.raw("agent", site.b_token)
    stuck.send(request("x", "memory_get", site.read(memory_id=big)), 5)
    select.select([stuck.sock], [], [], 5)  # the core has begun to write
    started = time.monotonic()
    site.owner.call("grant_revoke", {"grant_id": grant})
    assert time.monotonic() - started < REVOCATION_BOUND_SECONDS
    with pytest.raises((Disconnected, ConnectionError)):  # cut off, not completed
        stuck.receive(5)
    assert site.a.call("memory_list", {"purpose": site.PURPOSE})["total"] == 0


# -- failure ----------------------------------------------------------------------------


def test_audit_failure_closes_access(site: Site):
    site.grant()
    execute(
        site.db,
        "CREATE TRIGGER audit_full BEFORE INSERT ON audit_events"
        " BEGIN SELECT RAISE(ABORT, 'full'); END",
    )
    live, data = site.b, stored(site.db)
    for method, params in (
        ("memory_get", site.read()),
        ("memory_search", {"query": "decision", "purpose": site.PURPOSE}),
        ("memory_list", {"purpose": site.PURPOSE}),
    ):
        with pytest.raises(HearthError) as caught:
            live.call(method, params)
        assert caught.value.code == "unavailable" and site.BODY not in str(caught.value.as_dict())
    assert error_code(site.a.call, "memory_propose", site.memory()) == "unavailable"
    assert error_code(site.client("agent", site.b_token).connect) == "unavailable"
    assert error_code(site.owner.call, "memory_get", {"memory_id": site.d}) == "unavailable"
    assert stored(site.db) == data
    execute(site.db, "DROP TRIGGER audit_full")
    assert live.call("memory_get", site.read())["fields"] == {"body": site.BODY}


def test_a_busy_core_refuses_instead_of_waiting_forever(site: Site):
    with blocked_database(site.db):
        assert error_code(site.b.call, "memory_list", {"purpose": site.PURPOSE}) == "unavailable"
    assert site.b.call("memory_list", {"purpose": site.PURPOSE})["total"] == 0


def test_owner_lists_larger_than_a_frame_are_paged(site: Site):
    body = "\u5b57" * 65_536  # a Chinese sign, three bytes long
    made = {
        site.owner.call("memory_add", site.memory(title=str(number), body=body))["memory_id"]
        for number in range(8)
    }
    seen: list[str] = []
    cursor: dict[str, object] = {}
    pages = 0
    while True:
        page = site.owner.call("memory_search", {"query": body[0], **cursor})
        seen += [row["memory_id"] for row in page["items"]]
        pages += 1
        if page["next"] is None:
            break
        cursor = {"cursor": page["next"]}
    assert pages > 1 and len(seen) == 8 and set(seen) == made
