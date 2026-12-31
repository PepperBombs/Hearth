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

from hearth import runtime
from hearth.client import CoreClient, configured_core_uid
from hearth.errors import HearthError
from hearth.owner_service import initialize
from hearth.protocol import request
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
from tests.test_e2e import Lab, call, ok, refused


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
    assert site.a.call("memory_add", site.memory())["version"] == 1  # the first is unharmed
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
    assert owner.call("grant_list", {})["items"][0]["grant_id"] == grant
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
    kept = site.a.call("memory_add", site.memory())["memory_id"]
    site.grant(memory_id=kept)
    site.owner.call("grant_revoke", {"grant_id": site.grant()})
    before, audit = stored(site.db), site.audit()
    for end in (site.core.stop, site.core.kill):
        end()
        for method in ("memory_get", "memory_list"):
            params = site.read() if method == "memory_get" else {"purpose": site.PURPOSE}
            assert error_code(site.b.call, method, params) == "unavailable"
        assert error_code(site.a.call, "memory_add", site.memory()) == "unavailable"  # never sent
        assert error_code(site.owner.call, "grant_list", {}) == "unavailable"
        site.core.start()
        # The same client objects reconnect with a new handshake.
        assert error_code(site.b.call, "memory_get", site.read()) == "not_found"
        assert site.b.call("memory_get", site.read(memory_id=kept))["fields"] == {"body": site.BODY}
        assert stored(site.db) == before
        assert site.audit()[: len(audit)] == audit


def write_until_stopped(site: Site, number: signal.Signals) -> tuple[list[str], list[str]]:
    """Three writers. Returns titles that were acknowledged and titles left unknown."""
    acknowledged: list[str] = []
    unknown: list[str] = []

    def writer(name: int) -> None:
        client = site.client("agent", site.a_token)
        for number in range(10_000):
            title = f"w{name}-{number}"
            try:
                client.call("memory_add", site.memory(title=title))
            except HearthError as error:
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
    acknowledged, unknown = write_until_stopped(site, number)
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
    assert site.a.call("memory_add", site.memory())["version"] == 1


def test_core_killed_during_a_request(site: Site):
    """The write was sent but cannot commit; the client must not claim either way."""
    site.grant()
    site.a.connect()
    site.b.connect()
    outcomes: dict[str, str] = {}

    def attempt(name: str, client: CoreClient, method: str, params: dict) -> None:
        outcomes[name] = error_code(client.call, method, params)

    before = stored(site.db)
    with blocked_database(site.db):
        threads = [
            threading.Thread(target=attempt, args=("write", site.a, "memory_add", site.memory())),
            threading.Thread(target=attempt, args=("read", site.b, "memory_get", site.read())),
        ]
        for thread in threads:
            thread.start()
        wait_until(lambda: database_users(site.db) == {site.core.pid})
        time.sleep(0.2)
        site.core.kill()
        for thread in threads:
            thread.join()
    assert outcomes == {"write": "outcome_unknown", "read": "unavailable"}
    site.core.start()
    assert stored(site.db) == before
    assert site.b.call("memory_get", site.read())["fields"] == {"body": site.BODY}


def test_lost_write_response_is_not_repeated(site: Site, tmp_path: Path):
    """The core commits, but a proxy drops the response."""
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
            far = site.raw("agent")
            far.send(hello, 5)
            near.send(far.receive(5), 5)
            far.send(near.receive(5), 5)
            assert far.receive(5)["ok"] is True
            near.close()
            far.close()

    thread = threading.Thread(target=proxy, daemon=True)
    thread.start()
    client = CoreClient(tmp_path / "proxy.sock", "agent", site.a_token)
    with pytest.raises(HearthError) as caught:
        client.call("memory_add", site.memory(title="once"))
    assert caught.value.code == "outcome_unknown"
    time.sleep(0.3)
    assert len(connections) == 1
    assert [row["title"] for row in table(site.db, "memory_versions")].count("once") == 1
    listener.shutdown(socket.SHUT_RDWR)
    listener.close()


def test_sigterm_lets_a_running_request_finish(site: Site):
    result: list[object] = []
    assert site.core.process is not None
    site.a.connect()
    with blocked_database(site.db):
        thread = threading.Thread(
            target=lambda: result.append(site.a.call("memory_add", site.memory(title="last")))
        )
        thread.start()
        wait_until(lambda: database_users(site.db) == {site.core.pid})
        site.core.process.send_signal(signal.SIGTERM)
        wait_until(lambda: not site.core.agent_socket.exists())
    thread.join()
    assert site.core.process.wait(timeout=10) == 0
    assert len(result) == 1
    assert table(site.db, "memory_versions")[-1]["title"] == "last"


def test_a_client_that_vanishes_harms_nobody(site: Site):
    gone = site.raw("agent", site.a_token)
    with blocked_database(site.db):
        gone.send(request("x", "memory_add", site.memory(title="vanished")), 5)
        wait_until(lambda: database_users(site.db) == {site.core.pid})
        gone.close()
    assert site.b.call("memory_list", {"purpose": site.PURPOSE})["total"] == 0
    versions = [row for row in table(site.db, "memory_versions") if row["title"] == "vanished"]
    assert len(versions) == 1  # it had been received completely, so it is whole
    stored(site.db)  # includes the integrity check


# -- through real MCP bridges ------------------------------------------------------------------


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    lab = Lab(tmp_path)
    lab.initialize()
    return lab


DECISION = {"kind": "decision", "title": "存储方案", "body": "项目决定采用本地存储"}


def test_bridge_outlives_the_core_without_reading_the_database(lab: Lab):
    _, credential = lab.agent("agent-a", "--write-scope", "project:hearth")
    listing = {"purpose": "project handover"}

    async def scenario() -> None:
        async with lab.session(credential) as client:
            await ok(client, "memory_add", scope="project:hearth", **DECISION)
            lab.core.stop()
            for tool, arguments in (
                ("memory_list", listing),
                ("memory_add", {"scope": "project:hearth", **DECISION}),
                ("no_such_tool", {}),
            ):
                assert (await refused(client, tool, **arguments))["error"]["code"] == "unavailable"
            lab.core.start()
            await ok(client, "memory_list", **listing)

            async def write(outcome: list[str]) -> None:
                failed, payload = await call(
                    client, "memory_add", scope="project:hearth", **DECISION
                )
                outcome.append(payload["error"]["code"] if failed else "written")

            outcome: list[str] = []
            with blocked_database(lab.db):
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(write, outcome)
                    while not database_users(lab.db):
                        await anyio.sleep(0.01)
                    lab.core.kill()
            assert outcome == ["outcome_unknown"]

    anyio.run(scenario)
    assert len(table(lab.db, "memories")) == 1
    done = lab.command("memory-search")
    assert done.returncode == 1 and "unavailable" in done.stderr


def test_two_bridges_updating_the_same_version(lab: Lab):
    _, credential = lab.agent("agent-a", "--write-scope", "project:hearth")

    async def scenario() -> list[object]:
        results: list[object] = []
        async with lab.session(credential) as one, lab.session(credential) as two:
            made = await ok(one, "memory_add", scope="project:hearth", **DECISION)
            update = {"memory_id": made["memory_id"], **DECISION}

            async def attempt(client: object, version: int) -> None:
                failed, payload = await call(
                    client,  # type: ignore[arg-type]
                    "memory_update",
                    expected_version=version,
                    **update,
                )
                results.append(payload["error"]["code"] if failed else payload["version"])

            for version in range(1, 6):
                async with anyio.create_task_group() as tasks:
                    for client in (one, two):
                        tasks.start_soon(attempt, client, version)
        return results

    results = anyio.run(scenario)
    assert results.count("version_conflict") == 5
    assert sorted(item for item in results if isinstance(item, int)) == [2, 3, 4, 5, 6]


def test_bridge_killed_during_a_request(lab: Lab):
    _, credential = lab.agent("agent-a", "--write-scope", "project:hearth")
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
    write = {"name": "memory_add", "arguments": {"scope": "project:hearth", **DECISION}}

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
    assert len(data["memories"]) == len(data["memory_versions"]) == 1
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
