"""When ``verify-separation`` may say "verified", "unverified" or "failed"."""

from __future__ import annotations

import copy
import errno
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from isolation import environment as env
from isolation import real_core
from isolation.cli import main
from tests.harness import require_namespaces
from tests.namespaces import lacking

REPO = Path(__file__).resolve().parents[1]
IDENTITIES = "six_distinct_identities_and_separate_channel_groups"

# Written out again, so that nobody can relax isolation/ alone: kind, uid, gid, mode.
LAYOUT = {
    "root": ("dir", 0, 0, 0o711),
    "data_dir": ("dir", 1, 1, 0o700),
    "database": ("file", 1, 1, 0o600),
    "runtime_dir": ("dir", 1, 1, 0o711),
    "runtime_owner_dir": ("dir", 1, 5, 0o750),
    "runtime_agent_dir": ("dir", 1, 6, 0o750),
    "owner_dir": ("dir", 2, 2, 0o700),
    "owner_credential": ("file", 2, 2, 0o600),
    "agents_root": ("dir", 0, 0, 0o711),
    "agent_a_dir": ("dir", 3, 3, 0o700),
    "agent_a_credential": ("file", 3, 3, 0o600),
    "agent_b_dir": ("dir", 4, 4, 0o700),
    "agent_b_credential": ("file", 4, 4, 0o600),
    "owner_socket": ("socket", 1, 5, 0o660),
    "agent_socket": ("socket", 1, 6, 0o660),
    "gateway_state_dir": ("dir", 2, 2, 0o700),
    "ember_dir": ("dir", 7, 7, 0o700),
    "ember_credential": ("file", 7, 7, 0o600),
    "ember_state_dir": ("dir", 7, 7, 0o700),
    "runtime_ember_dir": ("dir", 7, 9, 0o2750),
    "runtime_inference_dir": ("dir", 8, 10, 0o2750),
    "ember_socket": ("socket", 7, 9, 0o660),
    "inference_socket": ("socket", 8, 10, 0o660),
}
IDS = {"core": 1, "owner": 2, "agent-a": 3, "agent-b": 4, "ember": 7, "inference": 8}
MAPPING: dict[str, Any] = {
    "inner_roles": IDS,
    "inner_primary_gids": IDS,
    "channel_gids": {"owner": 5, "agent": 6, "ember": 9, "inference": 10},
    "supplementary_groups": {
        "core": [5, 6], "owner": [5, 9], "agent-a": [6], "agent-b": [6],
        "ember": [6, 10], "inference": [],
    },
}


@pytest.fixture
def base() -> Iterator[Path]:
    """The mapped users have to get through it, which pytest's own directory prevents."""
    with tempfile.TemporaryDirectory(prefix="hearth-verdict-", dir="/tmp") as name:
        os.chmod(name, 0o755)
        yield Path(name)


def fake_tools(directory: Path, **status: int) -> str:
    directory.mkdir()
    for name, code in status.items():
        (directory / name).write_text(f"#!/bin/sh\nexit {code}\n")
        (directory / name).chmod(0o755)
    return str(directory)


def isolation(*arguments: str, path: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "isolation", *arguments], cwd=REPO, capture_output=True,
        text=True, check=False, timeout=60,
        env={**os.environ, "PATH": f"{path}:/usr/bin:/bin" if path else os.environ["PATH"]},
    )  # fmt: skip


# -- lacking host or failure -----------------------------------------------------------


@pytest.mark.parametrize("tool", ["newuidmap", "newgidmap"])
def test_a_mapping_tool_that_fails_after_preflight_is_a_failure(
    tool: str, base: Path, monkeypatch
) -> None:
    """Needs nothing of the host: preflight and the namespace itself are given."""
    tools = Path(fake_tools(base / "bin", **{"newuidmap": 0, "newgidmap": 0, tool: 1}))
    ready = {
        "userns_prerequisites_ready": True,
        "newuidmap": str(tools / "newuidmap"),
        "newgidmap": str(tools / "newgidmap"),
        "subuid": {"start": 100000, "count": 65536},
        "subgid": {"start": 100000, "count": 65536},
    }
    monkeypatch.setattr(env, "preflight", lambda: ready)
    monkeypatch.setattr(env, "_unshare", lambda _namespaces: None)
    root = base / "run"
    for keep in (False, True):
        result = env.verify_separation(root, keep=keep)
        assert result["status"] == "failed" and f"{tool} failed" in result["error"]
        assert result["cleanup"] == {"removed": True} and not root.exists()
    (tools / tool).write_text("not a program")  # it cannot even be started
    result = env.verify_separation(root)
    assert result["status"] == "failed" and f"{tool} failed" in result["error"]
    with pytest.raises(env.IsolationError, match=f"{tool} failed") as raised:
        env.prepare_userns(root)
    assert not isinstance(raised.value, env.PrerequisiteError) and not root.exists()


@pytest.mark.parametrize("tool", ["newuidmap", "newgidmap"])
def test_the_command_exits_with_1_if_a_mapping_tool_fails(tool: str, base: Path) -> None:
    require_namespaces()
    path = fake_tools(base / "bin", **{tool: 1})
    root = base / "run"
    done = isolation("verify-separation", "--root", str(root), path=path)
    result = json.loads(done.stdout)
    assert (done.returncode, result["status"]) == (1, "failed"), done.stderr
    assert f"{tool} failed" in result["error"] and not root.exists()
    assert f"{tool} failed" in result["reason"]  # where an unverified result has it too
    done = isolation("prepare", "--mode", "userns", "--root", str(root), path=path)
    assert done.returncode == 1 and f"{tool} failed" in done.stderr and not root.exists()

    # The same tool fails for a layout that is there: a failure too, and it stays.
    assert isolation("prepare", "--mode", "userns", "--root", str(root)).returncode == 0
    for command in (
        ["run-role", "--root", str(root), "--role", "core", "--", "/usr/bin/true"],
        ["bootstrap", "--root", str(root)],
        ["destroy", "--root", str(root)],
    ):
        done = isolation(*command, path=path)
        assert done.returncode == 1 and f"{tool} failed" in done.stderr, command
    assert isolation("destroy", "--root", str(root)).returncode == 0 and not root.exists()


@pytest.mark.parametrize("ending", ["error", "death"])
def test_a_layout_that_could_not_be_finished_is_removed(
    ending: str, base: Path, monkeypatch
) -> None:
    require_namespaces()

    def broken(*_arguments: object) -> None:
        if ending == "death":
            os._exit(9)
        raise OSError(errno.EIO, "synthetic")

    # The manifest comes last, so directories of all users exist by then.
    monkeypatch.setattr(env, "_write_manifest", broken)
    root = base / "run"
    result = env.verify_separation(root, keep=True)
    assert result["status"] == "failed" and result["cleanup"] == {"removed": True}
    assert ("synthetic" if ending == "error" else "status 9") in result["error"]
    assert not root.exists()
    if ending == "error":
        with pytest.raises(env.IsolationError, match="synthetic"):
            env.prepare_userns(root)
        assert not root.exists()
        root.mkdir(mode=0o750)
        with pytest.raises(env.IsolationError, match="synthetic"):
            env.prepare_userns(root)
        assert list(root.iterdir()) == [] and root.stat().st_mode & 0o777 == 0o750


def test_a_root_that_appears_meanwhile_is_not_removed(base: Path, monkeypatch) -> None:
    require_namespaces()
    root, host = base / "run", env.require_host()

    def appears() -> env.Host:
        root.mkdir()
        (root / "important").write_text("keep")
        return host

    monkeypatch.setattr(env, "require_host", appears)
    result = env.verify_separation(root)
    assert result["status"] == "failed" and result["cleanup"] == {"removed": False}
    assert (root / "important").read_text() == "keep"


@pytest.mark.parametrize("refused", [env.CLONE_NEWUSER, env.CLONE_NEWPID])
def test_a_host_that_refuses_namespaces_is_unverified(
    refused: int, base: Path, monkeypatch
) -> None:
    def unshare(namespaces: int) -> None:
        if namespaces == refused:
            raise OSError(errno.EPERM, "refused by policy")

    monkeypatch.setattr(env, "_unshare", unshare)
    info = env.preflight()
    assert not info["userns_prerequisites_ready"]
    assert "refused by policy" in info["userns_prerequisites_reasons"][-1]
    result = env.verify_separation(base / "run")
    assert result["status"] == "unverified" and "refused by policy" in result["reason"]
    assert main(["verify-separation", "--root", str(base / "run")]) == 2
    assert not (base / "run").exists()


def test_preflight_and_the_tests_notice_a_real_refusal() -> None:
    """A used-up limit: tools and settings look fine, and yet the kernel refuses.

    The limit belongs to a user namespace of this test, not to the host.
    """
    require_namespaces()
    ask = (
        "import json; from isolation.environment import preflight; "
        "from tests.namespaces import lacking; "
        "print(json.dumps([preflight()['userns_prerequisites_reasons'], lacking()]))"
    )
    script = (
        'set -e; "$0" -c "$1"; '
        "exec 3< <(exec /usr/bin/unshare --user /bin/sh -c 'echo up; exec /usr/bin/sleep 60'); "
        "holder=$!; trap 'kill $holder' EXIT; read -r -u 3 _; "
        'echo 1 > /proc/sys/user/max_user_namespaces; "$0" -c "$1"'
    )
    done = subprocess.run(
        ["/usr/bin/unshare", "--user", "--map-root-user", "/bin/bash", "-c", script,
         sys.executable, ask],
        cwd=REPO, capture_output=True, text=True, check=True, timeout=60,
    )  # fmt: skip
    (free, free_tests), (used, used_tests) = map(json.loads, done.stdout.splitlines())
    # Inside, the user has no subordinate IDs, which is why there are other reasons.
    assert not any("refuses" in reason for reason in free)
    assert any("refuses unprivileged namespaces" in reason for reason in used)
    assert "user and pid namespaces" not in free_tests
    assert "user and pid namespaces" in used_tests


def test_preflight_and_the_tests_agree_about_this_host() -> None:
    assert env.preflight()["userns_prerequisites_ready"] == (lacking() == "")


def test_a_missing_dependency_is_a_failure(monkeypatch) -> None:
    def missing(name: str) -> list[str]:
        raise real_core.importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(real_core.importlib.metadata, "requires", missing)
    with pytest.raises(env.IsolationError, match="not installed") as raised:
        real_core._runtime_distributions()
    assert not isinstance(raised.value, env.PrerequisiteError)


def test_a_subordinate_range_may_name_the_user_by_number(tmp_path: Path) -> None:
    (tmp_path / "subuid").write_text("other:1:9\n1000:100000:65536\n")
    found = env.parse_subid(str(tmp_path / "subuid"), ("someone", "1000"), 4)
    assert found == env.SubIdRange(100000, 65536)


# -- required checks -------------------------------------------------------------------


def complete_layout() -> list[dict[str, Any]]:
    names = {"core": 0, "owner": 1, "a": 2, "b": 3, "ember": 6, "inference": 7}
    outer = {role: 100000 + index for role, index in names.items()}
    channels = {
        "owner": {"gid": 5, "outer_gid": 100004},
        "agent": {"gid": 6, "outer_gid": 100005},
        "ember": {"gid": 9, "outer_gid": 100008},
        "inference": {"gid": 10, "outer_gid": 100009},
    }
    actual = {**MAPPING, "outer_uids": outer, "outer_gids": outer, "channel_groups": channels}
    rows: list[dict[str, Any]] = [
        {"name": IDENTITIES, "ok": True, "expected": MAPPING, "actual": actual}
    ]
    for name, values in LAYOUT.items():
        answer = dict(zip(("kind", "uid", "gid", "mode"), values, strict=True))
        rows.append({"name": name, "ok": True, "expected": answer, "actual": dict(answer)})
    return copy.deepcopy(rows)


def complete_probes() -> dict[str, list[dict[str, Any]]]:
    return {
        role: [
            {"name": name, "ok": True, "expected": answer, "actual": answer, "errno": errno.EACCES}
            for name, answer in required.items()
        ]
        for role, required in env.REQUIRED_PROBES.items()
    }


def judged(layout: list[dict[str, Any]]) -> list[str]:
    return [entry["name"] for entry in env._missing_checks(layout, complete_probes())]


def test_the_complete_layout_is_accepted_and_lists_every_required_check() -> None:
    assert judged(complete_layout()) == []
    assert set(env.REQUIRED_LAYOUT_CHECKS) == {IDENTITIES, *LAYOUT}


@pytest.mark.parametrize("name", [IDENTITIES, *LAYOUT])
def test_no_layout_check_sets_its_own_standard(name: str) -> None:
    """Every entry says ``ok``. Only the required values may decide."""
    number = [IDENTITIES, *LAYOUT].index(name)
    other: dict[str, Any] = {"kind": "other", "uid": 99, "gid": 99, "mode": 0o777}
    if name == IDENTITIES:
        other = {key: {**value, "agent-b": 3, "agent": 5} for key, value in MAPPING.items()}
    for field, value in other.items():
        for changed in (("expected", "actual"), ("expected",), ("actual",)):
            layout = complete_layout()
            for side in changed:
                layout[number][side][field] = value
            assert judged(layout) == [name], (field, changed)
    layout = complete_layout()
    del layout[number]["actual"]
    assert judged(layout) == [name]
    assert judged([*complete_layout(), complete_layout()[number]]) == [name]
    layout = complete_layout()
    del layout[number]
    assert judged(layout) == [name]


def test_two_identities_with_one_outer_id_are_not_distinct() -> None:
    for key in ("outer_uids", "outer_gids"):
        layout = complete_layout()
        layout[0]["actual"][key] = {**layout[0]["actual"][key], "b": 100002}
        assert judged(layout) == [IDENTITIES]
    layout = complete_layout()
    layout[0]["actual"]["channel_groups"]["agent"]["outer_gid"] = 100002
    assert judged(layout) == [IDENTITIES]


@pytest.mark.parametrize("name", LAYOUT)
def test_a_layout_weakened_together_with_its_check_fails(name: str, monkeypatch) -> None:
    require_namespaces()
    check = env._layout_check

    def weakened(
        item: str, path: str, kind: str, uid: int | None, gid: int | None, mode: int
    ) -> dict[str, Any]:
        if item == name:
            mode |= 0o002 if mode & 0o020 else 0o020
            os.chmod(path, mode)
        entry = check(item, path, kind, uid, gid, mode)
        assert entry["ok"]
        return entry

    monkeypatch.setattr(env, "_layout_check", weakened)
    result = env.verify_separation()
    # No probe notices, so it is the pinned value that does.
    assert [entry["name"] for entry in result["failed_checks"]] == [name]
    assert result["status"] == "failed" and result["cleanup"] == {"removed": True}


def test_identities_weakened_together_with_their_check_fail(monkeypatch) -> None:
    require_namespaces()
    monkeypatch.setitem(env.ROLE_GROUPS, "core", [5, 6, 3])
    result = env.verify_separation()
    assert result["status"] == "failed"
    assert IDENTITIES in [entry["name"] for entry in result["failed_checks"]]


def test_a_probe_is_judged_by_its_answer() -> None:
    assert env._wrong_answers(complete_probes()) == []
    for role, required in env.REQUIRED_PROBES.items():
        for index, (name, answer) in enumerate(required.items()):
            changes: list[dict[str, Any]] = [{"actual": "x"}]
            if answer == "denied":
                changes += [{"errno": errno.ENOENT}, {"errno": None}]
            for change in changes:
                probes = complete_probes()
                probes[role][index].update(change)
                wrong = env._wrong_answers(probes)
                assert [(entry["role"], entry["name"]) for entry in wrong] == [(role, name)]
