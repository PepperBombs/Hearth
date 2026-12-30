"""What the launcher hands to a role, and what is left when a role is over."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from isolation import environment as env
from tests.harness import require_namespaces, wait_until
from tests.test_isolation_real import PYTHON, REPO, Separated


@pytest.fixture
def layout() -> Iterator[Path]:
    require_namespaces()
    root = Path(tempfile.gettempdir()) / f"hearth-launch-{secrets.token_hex(8)}"
    env.prepare_userns(root)
    yield root
    if root.exists():
        env.destroy(root)


def role_command(root: Path, *command: str) -> list[str]:
    options = ["run-role", "--root", str(root), "--role", "agent-a", "--"]
    return [sys.executable, "-m", "isolation", *options, *command]


def running(mark: str) -> list[int]:
    """Processes of the host whose program got ``mark`` as an argument."""
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                arguments = (entry / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if arguments[0] == b"/usr/bin/sleep" and mark.encode() in arguments:
                found.append(int(entry.name))
    return found


def test_a_role_gets_three_descriptors_and_no_new_privileges(layout: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text("SYNTHETIC")
    secret.chmod(0o600)
    fd = os.open(secret, os.O_RDONLY)
    code = (
        "import json, os, sys\n"
        "def text():\n"
        "    try: return os.pread(int(sys.argv[1]), 9, 0).decode()\n"
        "    except OSError as error: return error.strerror\n"
        "names = sorted(map(int, os.listdir('/proc/self/fd')))\n"
        "status = open('/proc/self/status').read().split('\\n')\n"
        "status = [x for x in status if x[:6] in ('NoNewP', 'CapEff')]\n"
        "print(json.dumps([text(), names, os.getcwd(), status]))\n"
    )
    program = [PYTHON, "-I", "-c", code, str(fd)]
    try:
        seen = {
            name: json.loads(
                subprocess.run(
                    command, cwd=REPO, pass_fds=(fd,), stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, check=True, timeout=20,
                ).stdout
            )
            for name, command in (("plain", program), ("role", role_command(layout, *program)))
        }  # fmt: skip
    finally:
        os.close(fd)
    assert seen["plain"][0] == "SYNTHETIC"  # the control: it really is inheritable
    assert seen["role"][0] == "Bad file descriptor"
    assert seen["role"][1][:3] == [0, 1, 2] and len(seen["role"][1]) == 4  # 3 is the listing
    assert (seen["plain"][2], seen["role"][2]) == (str(REPO), "/")
    assert seen["role"][3] == ["CapEff:\t0000000000000000", "NoNewPrivs:\t1"]


@pytest.mark.parametrize("ending", ["exit", "terminated", "killed"])
def test_everything_a_role_started_ends_with_it(layout: Path, ending: str) -> None:
    mark = f"{600 + secrets.randbelow(300)}.{secrets.randbelow(10**9)}"
    script = (
        f"/usr/bin/sleep {mark} & "
        f"/usr/bin/setsid /usr/bin/setsid /usr/bin/sleep {mark} </dev/null >/dev/null 2>&1 & "
        f"(trap '' TERM HUP; exec /usr/bin/sleep {mark}) & "
        "echo started; read line; exit 7"
    )
    wrapper = subprocess.Popen(
        role_command(layout, "/bin/sh", "-c", script), cwd=REPO, text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )  # fmt: skip
    assert wrapper.stdin is not None and wrapper.stdout is not None
    assert wrapper.stdout.readline() == "started\n"
    wait_until(lambda: len(running(mark)) == 3)

    # While it runs, the layout stays.
    with pytest.raises(env.IsolationError, match="still running"):
        env.destroy(layout)
    assert (layout / "isolation.json").exists() and len(running(mark)) == 3

    if ending == "exit":
        wrapper.stdin.write("\n")
        wrapper.stdin.flush()
        assert wrapper.wait(timeout=20) == 7
        assert running(mark) == []
    elif ending == "terminated":
        wrapper.send_signal(signal.SIGTERM)
        assert wrapper.wait(timeout=20) == 128 + signal.SIGTERM
        assert running(mark) == []
    else:
        wrapper.kill()
        wrapper.wait(timeout=20)
        wait_until(lambda: running(mark) == [])
    wrapper.stdin.close()
    wrapper.stdout.close()
    assert env.destroy(layout)["status"] == "removed"


def test_a_role_killed_before_it_began_is_reported_as_killed(layout: Path) -> None:
    def kill(pid: int) -> None:
        """Before it is told to go on. The kernel has closed its pipes once this returns."""
        os.kill(pid, signal.SIGKILL)
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)

    status = env.run_role(layout, "core", ["/usr/bin/true"], on_started=kill)
    assert status == 128 + signal.SIGKILL
    assert env.run_role(layout, "core", ["/usr/bin/true"]) == 0


def test_the_caller_gets_its_signal_handlers_back(layout: Path) -> None:
    before = [signal.getsignal(number) for number in env.STOP_SIGNALS]
    assert env.run_role(layout, "core", ["/usr/bin/true"]) == 0
    assert [signal.getsignal(number) for number in env.STOP_SIGNALS] == before


def test_destroy_removes_only_the_layout_its_manifest_names(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(env, "DESTROY_WAIT_SECONDS", 0.2)
    real, victim = tmp_path / "real", tmp_path / "victim"
    env.prepare_single_user(real)
    victim.mkdir()
    (victim / "important").write_text("keep")
    shutil.copy(real / "isolation.json", victim)
    for action in (
        lambda: env.destroy(victim),
        lambda: env.run_role(victim, "core", ["/usr/bin/true"]),
    ):
        with pytest.raises(env.IsolationError, match="another root"):
            action()
    assert (victim / "important").read_text() == "keep"
    moved = tmp_path / "moved"
    real.rename(moved)
    with pytest.raises(env.IsolationError, match="another root"):
        env.destroy(moved)
    moved.rename(real)

    (real / "outside").symlink_to(victim)
    with env.layout_lock(real), pytest.raises(env.IsolationError, match="still running"):
        env.destroy(real)
    assert env.destroy(real)["status"] == "removed"
    assert not real.exists() and (victim / "important").read_text() == "keep"


@pytest.mark.parametrize("role", env.ROLES)
def test_verified_needs_every_required_check(role: str, monkeypatch) -> None:
    require_namespaces()
    probe = env._probe_role

    def result(change) -> dict:
        monkeypatch.setattr(
            env, "_probe_role", lambda name, m: change(probe(name, m)) if name == role else
            probe(name, m),
        )  # fmt: skip
        outcome = env.verify_separation()
        assert outcome["cleanup"] == {"removed": True}
        return outcome

    assert result(lambda checks: checks)["status"] == "verified"
    lost = result(lambda checks: checks[:-1])
    assert lost["status"] == "failed" and len(lost["failed_checks"]) == 1
    assert lost["failed_checks"][0]["role"] == role
    # Asking for the opposite and getting it is not the required check either.
    turned = result(lambda checks: [*checks[:-1], {**checks[-1], "expected": "x", "actual": "x"}])
    assert turned["status"] == "failed"
    assert result(lambda checks: [*checks, checks[-1]])["status"] == "failed"
    assert result(lambda checks: [])["status"] == "failed"


def test_the_required_checks_are_the_ones_that_run() -> None:
    require_namespaces()
    outcome = env.verify_separation()
    ran = {role: [item["name"] for item in rows] for role, rows in outcome["probe_checks"].items()}
    assert ran.keys() == env.REQUIRED_PROBES.keys()
    for role, names in ran.items():
        assert sorted(names) == sorted(env.REQUIRED_PROBES[role])
    layout = [item["name"] for item in outcome["layout_checks"]]
    assert sorted(layout) == sorted(env.REQUIRED_LAYOUT_CHECKS)


def test_a_failed_bootstrap_is_not_a_skip(monkeypatch) -> None:
    """argparse and a missing mapping tool both exit with 2."""
    for code in (1, 2):
        broken = subprocess.CompletedProcess([], code, "", "invalid choice: 'bootstrap'")
        monkeypatch.setattr(Separated, "isolation", staticmethod(lambda *_a, _b=broken, **_k: _b))
        try:
            Separated(Path("/nonexistent")).bootstrap()
        except AssertionError:
            continue
        except BaseException as error:
            pytest.fail(f"bootstrap ended with {type(error).__name__}")
        pytest.fail("a failed bootstrap went unnoticed")


def test_a_host_without_the_tools_is_skipped_as_unverified(monkeypatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(pytest.skip.Exception, match="UNVERIFIED.*newuidmap"):
        require_namespaces()
    assert env.verify_separation()["status"] == "unverified"
