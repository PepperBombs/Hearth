"""Life cycle of the real core: start, refusal, crash, restart, and its clients."""

from __future__ import annotations

import json
import os
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import anyio
import pytest
from mcp import Client

from hearth import runtime
from hearth.client import CoreClient, configured_core_uid
from hearth.errors import HearthError
from hearth.owner_service import initialize
from hearth.protocol import Channel, request
from hearth.runtime import ChannelAccess, RuntimeRefusal
from hearth.storage import Database
from hearth.wire import Disconnected, Wire
from tests.conftest import World, error_code
from tests.harness import (
    SRC,
    CoreProcess,
    Site,
    blocked_database,
    database_users,
    stored,
    table,
    wait_until,
)
from tests.test_e2e import PURPOSE, SCOPE, Lab, call, ok, refused


@pytest.fixture
def site(tmp_path: Path) -> Site:
    return Site(tmp_path)


@pytest.fixture
def bare(tmp_path: Path) -> CoreProcess:
    """An initialised core that has not been started."""
    core = CoreProcess(tmp_path / "data", tmp_path / "run")
    core.init(tmp_path / "owner.credential")
    return core


# -- start-up ---------------------------------------------------------------------------


def test_modes_and_clean_stop(bare: CoreProcess):
    bare.start()
    for path, mode in (
        (bare.runtime, 0o700), (bare.agent_socket.parent, 0o700), (bare.agent_socket, 0o600),
        (bare.owner_socket.parent, 0o700), (bare.owner_socket, 0o600),
    ):  # fmt: skip
        assert stat.S_IMODE(path.lstat().st_mode) == mode, path
    bare.stop()
    assert not bare.agent_socket.exists() and not bare.owner_socket.exists()
    bare.start()
    bare.stop()


@pytest.mark.parametrize("mode", [0o710, 0o750, 0o2710])
def test_group_sockets_for_separated_users(bare: CoreProcess, mode: int):
    for name in ("agent", "owner"):
        directory = bare.runtime / name
        directory.mkdir(parents=True)
        directory.chmod(mode)
    bare.runtime.chmod(0o711)
    ids = (str(os.getuid()), str(os.getgid()))
    bare.options = (
        "--mode", "separated", "--agent-uid", str(os.getuid() + 1),
        "--agent-gid", ids[1], "--owner-uid", ids[0], "--owner-gid", ids[1],
    )  # fmt: skip
    bare.start()
    for path in (bare.agent_socket, bare.owner_socket):
        info = path.lstat()
        assert (stat.S_IMODE(info.st_mode), info.st_gid) == (0o660, os.getgid())
    bare.stop()
    for bad in (0o700, 0o770, 0o711, 0o755, 0o730):
        bare.agent_socket.parent.chmod(bad)
        assert "0710 or 0750" in bare.refusal(), oct(bad)
    bare.agent_socket.parent.chmod(mode)
    bare.options = ("--mode", "separated", "--agent-gid", ids[1])
    assert "uids" in bare.refusal()


def test_sockets_are_never_open_wider(bare: CoreProcess, monkeypatch, tmp_path: Path):
    """The mode comes from the umask at bind time; nothing is tightened later."""

    def fail(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("mode changed after creation")

    monkeypatch.setattr(os, "chmod", fail)
    monkeypatch.setattr(os, "fchmod", fail)
    access = ChannelAccess(frozenset({os.getuid()}))
    previous = os.umask(0)
    try:
        runtime.prepare_runtime(bare.runtime, bare.data, {"agent": access})
        listener = runtime.listen(bare.runtime, "agent", access, 1)
        assert os.umask(0) == 0
    finally:
        os.umask(previous)
    assert stat.S_IMODE(bare.agent_socket.lstat().st_mode) == 0o600
    assert stat.S_IMODE(bare.agent_socket.parent.lstat().st_mode) == 0o700
    listener.close()


def test_unsafe_directories_are_refused(bare: CoreProcess, tmp_path: Path):
    bare.start()
    bare.stop()
    agent = bare.agent_socket.parent
    for path, good, bad in (
        (agent, 0o700, (0o755, 0o750, 0o710, 0o701, 0o777)),
        (bare.runtime, 0o700, (0o770, 0o777, 0o1777, 0o702)),
        (bare.data, 0o700, (0o770, 0o702)),
        (tmp_path, 0o700, (0o777, 0o770, 0o1777)),
        (bare.data / "hearth.db", 0o600, (0o644, 0o660)),
    ):
        for mode in bad:
            path.chmod(mode)
            bare.refusal()
        path.chmod(good)

    agent.rmdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    agent.symlink_to(elsewhere)
    assert "not a directory" in bare.refusal()
    agent.unlink()
    agent.mkdir(mode=0o700)

    linked = CoreProcess(bare.data, tmp_path / "linked")
    linked.runtime.symlink_to(bare.runtime)
    assert "not a directory" in linked.refusal()
    for inside in (bare.data / "run", bare.data):
        assert "contain" in CoreProcess(bare.data, inside).refusal()
    assert list(elsewhere.iterdir()) == []
    bare.start()


def test_only_a_stale_socket_is_removed(bare: CoreProcess, tmp_path: Path):
    bare.start()
    bare.kill()
    assert stat.S_ISSOCK(bare.agent_socket.lstat().st_mode)  # left behind by the crash
    bare.start()
    bare.stop()

    target = tmp_path / "precious"
    target.write_text("keep")
    other = socket.socket(socket.AF_UNIX)
    other.bind(str(tmp_path / "other.sock"))
    makers: list[Callable[[Path], object]] = [
        lambda path: path.symlink_to(target),
        lambda path: path.symlink_to(tmp_path / "other.sock"),
        lambda path: path.symlink_to(tmp_path / "dangling"),
        lambda path: path.write_text("a file"),
        lambda path: os.mkfifo(path),
    ]
    for make in makers:
        make(bare.owner_socket)
        before = bare.owner_socket.lstat()
        assert "not a stale socket" in bare.refusal()
        assert bare.owner_socket.lstat() == before
        assert not bare.agent_socket.exists()  # the first socket was taken down again
        bare.owner_socket.unlink()
    assert target.read_text() == "keep" and (tmp_path / "other.sock").exists()
    other.close()


def test_a_second_core_is_refused(site: Site, tmp_path: Path):
    data, run = site.core.data, site.core.runtime
    assert "another core" in site.core.refusal()
    assert "another core" in CoreProcess(data, tmp_path / "run2").refusal()
    other = CoreProcess(tmp_path / "data2", run)
    other.init(tmp_path / "owner2.credential")
    assert "another core" in other.refusal()
    for command in (
        ("migrate", "--data-dir", str(data)),
        ("init", "--data-dir", str(data), "--credential-out", str(tmp_path / "x")),
    ):
        done = CoreProcess.command(*command)
        assert done.returncode == 1 and "another core" in done.stderr
    assert not (tmp_path / "x").exists()
    recorded = site.a.call("memory_propose", site.memory())["status"]
    assert recorded == "waits_for_owner"  # the first is unharmed
    site.core.stop()
    assert CoreProcess.command("migrate", "--data-dir", str(data)).returncode == 0


def test_missing_database_is_never_created_by_serving(tmp_path: Path):
    core = CoreProcess(tmp_path / "data", tmp_path / "run")
    core.data.mkdir(mode=0o700)
    assert "database not found" in core.refusal()
    assert not (core.data / "hearth.db").exists()


def test_phase_1_database_opens_with_its_data(world: World, tmp_path: Path):
    """The world fixture builds a database without any core process."""
    grant = world.grant()
    before = stored(world.path)
    core = CoreProcess(world.path.parent, tmp_path / "run")
    core.start()
    assert stored(world.path) == before
    # Its clock starts in 2027, so the grant may not be valid yet; the owner sees it all.
    owner = CoreClient(core.owner_socket, "owner", world.owner_token)
    grants = owner.call("grant_list", {})["items"]  # made in one moment, so in any order
    assert {row["grant_id"] for row in grants if row["action"] == "read"} == {grant}
    assert sorted(row["action"] for row in grants) == ["disclose", "read"]
    found = {row["memory_id"] for row in owner.call("memory_search", {})["items"]}
    assert found == {world.d, world.p}


def test_mode_is_explicit_and_fails_safe(bare: CoreProcess):
    own, other = str(os.getuid()), str(os.getuid() + 1)
    data = ("--data-dir", str(bare.data), "--runtime-dir", str(bare.runtime))
    done = bare.command("serve", *data)
    assert done.returncode == 2 and "--mode" in done.stderr
    for options, reason in (
        (("--mode", "single-user", "--agent-uid", other), "separated"),
        (("--mode", "single-user", "--agent-uid", own, "--agent-uid", other), "separated"),
        (("--mode", "single-user", "--owner-uid", other), "separated"),
        (("--mode", "separated"), "--agent-uid"),
        (("--mode", "separated", "--agent-uid", own), "share the uid"),
        (("--mode", "separated", "--agent-uid", other, "--agent-uid", own), "share the uid"),
        (("--mode", "separated", "--agent-uid", other, "--owner-uid", other), "share the uid"),
    ):
        bare.options = options
        assert reason in bare.refusal(), options


def test_status_says_what_the_mode_is_worth(tmp_path: Path):
    site = Site(tmp_path)
    status = site.owner.call("core_status", {})
    assert (status["mode"], status["agent_uid_required"]) == ("single-user", False)
    assert status["agents_isolated_from_each_other"] is False
    assert status["note"].startswith("No isolation")
    site.core.stop()
    site.core.options = ("--mode", "separated", "--agent-uid", str(os.getuid() + 1))
    site.core.start()
    status = site.owner.call("core_status", {})
    assert (status["mode"], status["agent_uid_required"]) == ("separated", True)
    uid_map = Path("/proc/self/uid_map").read_text().split()
    assert status["uid_namespace"]["uid_map"][0].split() == uid_map[:3]


def test_peer_uid_is_an_additional_check(tmp_path: Path):
    site = Site(tmp_path)
    site.core.stop()
    site.core.options = ("--mode", "separated", "--agent-uid", str(os.getuid() + 1))
    site.core.start()
    assert error_code(site.b.call, "memory_list", {}) == "unauthenticated"
    assert (None, "session.start", "denied", "peer_uid_not_allowed") in site.reasons()
    assert {row["peer_uid"] for row in site.audit()} == {None, os.getuid()}
    assert len(site.owner.call("agent_list", {})["items"]) == 2


# -- restart and crash ------------------------------------------------------------------------


def test_restart_keeps_grants_and_revocations(site: Site):
    kept = site.claim()
    site.grant(memory_id=kept)
    site.owner.call("grant_revoke", {"grant_id": site.grant()})
    before, audit = stored(site.db), site.audit()
    for end in (site.core.stop, site.core.kill):
        end()
        for method in ("memory_get", "memory_list"):
            params = site.read() if method == "memory_get" else {"purpose": site.PURPOSE}
            assert error_code(site.b.call, method, params) == "unavailable"
        # Never sent.
        assert error_code(site.a.call, "memory_propose", site.memory()) == "unavailable"
        assert error_code(site.owner.call, "grant_list", {}) == "unavailable"
        site.core.start()
        # The same client objects reconnect with a new handshake.
        assert error_code(site.b.call, "memory_get", site.read()) == "not_found"
        assert site.b.call("memory_get", site.read(memory_id=kept))["fields"] == {"body": site.BODY}
        assert stored(site.db) == before
        assert site.audit()[: len(audit)] == audit


def write_until_stopped(
    site: Site, number: signal.Signals, clients: list[tuple[CoreClient, str]]
) -> tuple[list[str], list[str]]:
    """Three writers. Returns titles that were acknowledged and titles left unknown."""
    acknowledged: list[str] = []
    unknown: list[str] = []

    def writer(name: int) -> None:
        client, method = clients[name]
        for number in range(10_000):
            title = f"w{name}-{number}"
            try:
                client.call(method, site.memory(title=title))
            except HearthError as error:
                if error.code == "too_many_proposals":
                    continue  # refused for certain, and not among the acknowledged
                if error.code == "outcome_unknown":
                    unknown.append(title)
                else:
                    assert error.code == "unavailable"
                return
            acknowledged.append(title)

    threads = [threading.Thread(target=writer, args=(name,)) for name in range(3)]
    for thread in threads:
        thread.start()
    time.sleep(0.7)
    assert site.core.process is not None
    site.core.process.send_signal(number)
    status = site.core.process.wait(timeout=20)
    assert status == (0 if number == signal.SIGTERM else -signal.SIGKILL)
    for thread in threads:
        thread.join()
    return acknowledged, unknown


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGKILL])
def test_ending_during_writes_loses_and_repeats_nothing(site: Site, number: signal.Signals):
    """The owner's own memories, which is the only way in besides an approval."""
    token = site.owner_file.read_text().strip()
    clients = [(site.client("owner", token), "memory_add") for _ in range(3)]
    acknowledged, unknown = write_until_stopped(site, number, clients)
    assert len(acknowledged) > 3
    site.core.start()
    versions = [row for row in table(site.db, "memory_versions") if row["title"].startswith("w")]
    titles = [row["title"] for row in versions]
    assert len(titles) == len(set(titles))
    assert set(acknowledged) <= set(titles) <= set(acknowledged) | set(unknown)
    assert {row["memory_id"] for row in versions} <= {
        row["memory_id"] for row in stored(site.db)["memories"]
    }
    audited = {
        row["memory_id"]
        for row in site.audit()
        if (row["action"], row["result"]) == ("memory.add", "allowed")
    }
    assert {row["memory_id"] for row in versions} <= audited
    assert site.owner.call("memory_add", site.memory())["version"] == 1


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGKILL])
def test_ending_while_agents_propose_loses_and_repeats_nothing(
    site: Site, number: signal.Signals
):
    tokens = [site.agent(f"writer-{index}", site.SCOPE)[1] for index in range(3)]
    clients = [(site.client("agent", token), "memory_propose") for token in tokens]
    acknowledged, unknown = write_until_stopped(site, number, clients)
    assert acknowledged
    site.core.start()
    rows = table(site.db, "proposals")
    titles = [row["title"] for row in rows]
    assert len(titles) == len(set(titles))
    assert set(acknowledged) <= set(titles) <= set(acknowledged) | set(unknown)
    audited = {row["proposal_id"] for row in site.audit() if row["action"] == "proposal.create"}
    assert {row["proposal_id"] for row in rows} <= audited
    assert len(table(site.db, "memories")) == 2  # none of them became a memory


def test_core_killed_during_a_request(site: Site):
    """The writes were sent but cannot commit; the clients must not claim either way.

    One is an agent's proposal, one the owner's approval, which writes a memory.
    """
    site.grant()
    approval = site.propose(title="approved")
    site.a.connect()
    site.b.connect()
    outcomes: dict[str, str] = {}

    def attempt(name: str, client: CoreClient, method: str, params: dict) -> None:
        outcomes[name] = error_code(client.call, method, params)

    before, new = stored(site.db), site.memory(title="new")
    with blocked_database(site.db):
        threads = [
            threading.Thread(target=attempt, args=("write", site.a, "memory_propose", new)),
            threading.Thread(
                target=attempt, args=("approve", site.owner, "proposal_approve", approval)
            ),
            threading.Thread(target=attempt, args=("read", site.b, "memory_get", site.read())),
        ]
        for thread in threads:
            thread.start()
        wait_until(lambda: database_users(site.db) == {site.core.pid})
        time.sleep(0.2)
        site.core.kill()
        for thread in threads:
            thread.join()
    assert outcomes == {
        "write": "outcome_unknown", "approve": "outcome_unknown", "read": "unavailable",
    }  # fmt: skip
    site.core.start()
    assert stored(site.db) == before
    assert site.b.call("memory_get", site.read())["fields"] == {"body": site.BODY}
    # The owner looks, sees that it still waits, and approves again. That makes one memory.
    assert site.owner.call("proposal_approve", approval)["version"] == 1
    assert [row["title"] for row in table(site.db, "memory_versions")].count("approved") == 1


@pytest.mark.parametrize("channel", ["agent", "owner"])
def test_lost_write_response_is_not_repeated(site: Site, tmp_path: Path, channel: Channel):
    """The core commits, but a proxy drops the response. By an agent it is a proposal, by
    the owner an approval that writes a memory."""
    approval = site.propose(title="once") if channel == "owner" else None
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(tmp_path / "proxy.sock"))
    listener.listen()
    connections = []

    def proxy() -> None:
        while True:
            try:
                near = Wire(listener.accept()[0])
            except OSError:
                return
            try:
                hello = near.receive(5)
            except Disconnected:  # only asked whether anybody is here
                near.close()
                continue
            connections.append(near)
            far = site.raw(channel)
            far.send(hello, 5)
            near.send(far.receive(5), 5)
            far.send(near.receive(5), 5)
            assert far.receive(5)["ok"] is True
            near.close()
            far.close()

    thread = threading.Thread(target=proxy, daemon=True)
    thread.start()
    token = site.a_token if channel == "agent" else site.owner_file.read_text().strip()
    client = CoreClient(tmp_path / "proxy.sock", channel, token)
    with pytest.raises(HearthError) as caught:
        if approval is None:
            client.call("memory_propose", site.memory(title="once"))
        else:
            client.call("proposal_approve", approval)
    assert caught.value.code == "outcome_unknown"
    time.sleep(0.3)
    assert len(connections) == 1
    written = "proposals" if approval is None else "memory_versions"
    assert [row["title"] for row in table(site.db, written)].count("once") == 1
    if approval is not None:  # approving again after an unknown result changes nothing
        data = stored(site.db)
        assert error_code(site.owner.call, "proposal_approve", approval) == "already_decided"
        assert stored(site.db) == data
        shown = site.owner.call("proposal_get", {"proposal_id": approval["proposal_id"]})
        assert (shown["state"], shown["result_version"]) == ("approved", 1)
    listener.shutdown(socket.SHUT_RDWR)
    listener.close()


@pytest.mark.parametrize("channel", ["agent", "owner"])
def test_sigterm_lets_a_running_request_finish(site: Site, channel: Channel):
    result: list[object] = []
    assert site.core.process is not None
    if channel == "agent":
        client, call_, written = site.a, ("memory_propose", site.memory(title="last")), "proposals"
    else:
        client, call_ = site.owner, ("proposal_approve", site.propose(title="last"))
        written = "memory_versions"
    client.connect()
    with blocked_database(site.db):
        thread = threading.Thread(target=lambda: result.append(client.call(*call_)))
        thread.start()
        wait_until(lambda: database_users(site.db) == {site.core.pid})
        site.core.process.send_signal(signal.SIGTERM)
        wait_until(lambda: not site.core.agent_socket.exists())
    thread.join()
    assert site.core.process.wait(timeout=10) == 0
    assert len(result) == 1
    assert table(site.db, written)[-1]["title"] == "last"


@pytest.mark.parametrize("channel", ["agent", "owner"])
def test_a_client_that_vanishes_harms_nobody(site: Site, channel: Channel):
    if channel == "agent":
        token, method, params = site.a_token, "memory_propose", site.memory(title="vanished")
    else:
        token, method = site.owner_file.read_text().strip(), "proposal_approve"
        params = site.propose(title="vanished")
    gone = site.raw(channel, token)
    with blocked_database(site.db):
        gone.send(request("x", method, params), 5)
        wait_until(lambda: database_users(site.db) == {site.core.pid})
        gone.close()
    assert site.b.call("memory_list", {"purpose": site.PURPOSE})["total"] == 0
    written = "proposals" if channel == "agent" else "memory_versions"
    versions = [row for row in table(site.db, written) if row["title"] == "vanished"]
    assert len(versions) == 1  # it had been received completely, so it is whole
    stored(site.db)  # includes the integrity check


# -- through real MCP bridges ------------------------------------------------------------------


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    lab = Lab(tmp_path)
    lab.initialize()
    return lab


DECISION = {
    "kind": "decision", "title": "Storage plan", "body": "Project decision: use local storage",
}  # fmt: skip


def test_bridge_outlives_the_core_without_reading_the_database(lab: Lab):
    _, credential = lab.agent("agent-a", "--propose-scope", "project:hearth")
    listing = {"purpose": "project handover"}

    async def scenario() -> None:
        async with lab.session(credential) as client:
            await ok(client, "memory_propose", scope="project:hearth", **DECISION)
            lab.core.stop()
            for tool, arguments in (
                ("memory_list", listing),
                ("memory_propose", {"scope": "project:hearth", **DECISION}),
                ("no_such_tool", {}),
            ):
                assert (await refused(client, tool, **arguments))["error"]["code"] == "unavailable"
            lab.core.start()
            await ok(client, "memory_list", **listing)

            async def write(outcome: list[str]) -> None:
                failed, payload = await call(
                    client, "memory_propose", scope="project:hearth", **second
                )
                outcome.append(payload["error"]["code"] if failed else "written")

            outcome: list[str] = []
            second = {**DECISION, "title": "Another one"}  # an equal one would be kept once anyway
            with blocked_database(lab.db):
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(write, outcome)
                    while not database_users(lab.db):
                        await anyio.sleep(0.01)
                    lab.core.kill()
            assert outcome == ["outcome_unknown"]

    anyio.run(scenario)
    assert len(table(lab.db, "proposals")) == 1 and table(lab.db, "memories") == []
    done = lab.command("memory-search")
    assert done.returncode == 1 and "unavailable" in done.stderr


def test_two_agents_changing_the_same_version_cannot_both_win(lab: Lab):
    """Both propose for version 1. After one is approved the other is out of date, and an
    approval of it that was prepared before is refused."""
    memory = lab.owner("memory-add", "--scope", SCOPE, "--kind", "decision",
                       "--title", "Storage plan", "--body-file", "-",
                       stdin="The original decision")["memory_id"]  # fmt: skip
    credentials = []
    for name in ("agent-a", "agent-b"):
        agent_id, credential = lab.agent(name, "--propose-scope", SCOPE)
        lab.share(agent_id, memory, "body")
        credentials.append(credential)

    async def scenario() -> list[object]:
        results: list[object] = []

        async def attempt(client: Client, body: str) -> None:
            made = await ok(
                client, "memory_propose_update", memory_id=memory, base_version=1,
                **{**DECISION, "body": body}, purpose=PURPOSE,
            )  # fmt: skip
            results.append(made["status"])

        async with lab.session(credentials[0]) as one, lab.session(credentials[1]) as two:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(attempt, one, "The version of A")
                tasks.start_soon(attempt, two, "The version of B")
        return results

    assert anyio.run(scenario) == ["waits_for_owner"] * 2  # neither learns of the other
    owner = lab.owner_client()
    shown = [
        owner.call("proposal_get", {"proposal_id": row["proposal_id"]})
        for row in owner.call("proposal_list", {})["items"]
    ]
    kinds = [[item["type"] for item in one["conflicts"]] for one in shown]
    assert kinds == [["other_proposal"], ["other_proposal"]]
    first, second = (
        {"proposal_id": one["proposal_id"], "digest": one["digest"], "revoke_older_grants": False}
        for one in shown
    )
    assert owner.call("proposal_approve", first)["version"] == 2
    data = stored(lab.db)
    assert error_code(owner.call, "proposal_approve", second) == "conflict"
    assert stored(lab.db) == data
    again = owner.call("proposal_get", {"proposal_id": second["proposal_id"]})
    (conflict,) = again["conflicts"]
    assert (conflict["type"], conflict["version"]) == ("newer_version", 2)
    assert again["state"] == "pending" and again["current"]["body"] == shown[0]["body"]


def test_approving_one_proposal_at_the_same_time_writes_one_memory(site: Site):
    approval = site.propose(title="once")
    token = site.owner_file.read_text().strip()
    owners = [site.client("owner", token) for _ in range(4)]
    results: list[object] = []

    def attempt(owner: CoreClient) -> None:
        try:
            results.append(owner.call("proposal_approve", approval)["version"])
        except HearthError as error:
            results.append(error.code)

    for owner in owners:
        owner.connect()
    with blocked_database(site.db):  # so that all of them wait for the same moment
        threads = [threading.Thread(target=attempt, args=(owner,)) for owner in owners]
        for thread in threads:
            thread.start()
        time.sleep(0.2)
    for thread in threads:
        thread.join()
    assert sorted(results, key=str) == [1, "already_decided", "already_decided", "already_decided"]
    assert [row["title"] for row in table(site.db, "memory_versions")].count("once") == 1


def test_bridge_killed_during_a_request(lab: Lab):
    _, credential = lab.agent("agent-a", "--propose-scope", "project:hearth")
    bridge = subprocess.Popen(
        [sys.executable, "-m", "hearth.mcp_server"],
        env={
            "PYTHONPATH": SRC,
            "HEARTH_AGENT_SOCKET": str(lab.core.agent_socket),
            "HEARTH_AGENT_CREDENTIAL_FILE": str(credential),
        },
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    assert bridge.stdin is not None and bridge.stdout is not None
    opening = {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    }  # fmt: skip
    write = {"name": "memory_propose", "arguments": {"scope": "project:hearth", **DECISION}}

    def say(**message: object) -> None:
        assert bridge.stdin is not None
        bridge.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        bridge.stdin.flush()

    say(id=1, method="initialize", params=opening)
    assert "result" in json.loads(bridge.stdout.readline())
    say(method="notifications/initialized")
    with blocked_database(lab.db):
        say(id=2, method="tools/call", params=write)
        wait_until(lambda: database_users(lab.db) == {lab.core.pid})
        bridge.kill()
        bridge.wait()
    bridge.stdin.close()
    bridge.stdout.close()
    lab.owner("purpose-add", "after")  # another client is unaffected
    data = stored(lab.db)
    assert len(data["proposals"]) == 1 and data["memories"] == data["memory_versions"] == []
    assert lab.core.process is not None and lab.core.process.poll() is None


# -- unit-level checks that need no process ------------------------------------------------------


def test_lock_file_must_be_our_own_regular_file(tmp_path: Path):
    (tmp_path / "core.lock").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(RuntimeRefusal):
        runtime.acquire_lock(tmp_path)
    assert not (tmp_path / "elsewhere").exists()
    (tmp_path / "core.lock").unlink()
    os.mkfifo(tmp_path / "core.lock")
    with pytest.raises(RuntimeRefusal):
        runtime.acquire_lock(tmp_path)


def test_client_reports_unavailable_for_things_that_are_not_a_core(tmp_path: Path):
    initialize(Database(tmp_path / "hearth.db"))
    for path in (tmp_path / "missing.sock", tmp_path / "hearth.db", tmp_path):
        client = CoreClient(path, "agent", "x")
        assert error_code(client.call, "memory_list", {}) == "unavailable"


def test_client_sends_no_credential_to_another_user(tmp_path: Path, monkeypatch):
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(tmp_path / "fake.sock"))
    listener.listen()
    listener.settimeout(5)
    client = CoreClient(tmp_path / "fake.sock", "agent", "x", os.geteuid() + 1)
    assert error_code(client.call, "memory_list", {}) == "unavailable"
    accepted = listener.accept()[0]
    accepted.settimeout(5)
    assert accepted.recv(100) == b""
    accepted.close()
    listener.close()

    assert configured_core_uid() is None
    monkeypatch.setenv("HEARTH_CORE_UID", "17")
    assert configured_core_uid() == 17
    for wrong in ("", "-1", "root", "²"):
        monkeypatch.setenv("HEARTH_CORE_UID", wrong)
        with pytest.raises(ValueError):
            configured_core_uid()
