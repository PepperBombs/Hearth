"""Stdlib tests for the Hearth 1.5 unprivileged isolation environment.

Run with:
    python3.11 -m unittest tests.test_isolation_env -v

These tests do not import src/hearth and need no third-party packages.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from isolation import environment as iso  # noqa: E402
from tests.namespaces import lacking  # noqa: E402

LISTENER_CODE = r"""
import json, os, select, socket, sys
runtime = os.environ["HEARTH_RUNTIME_DIR"]
paths = {
    "owner": os.path.join(runtime, "owner", "owner.sock"),
    "agent": os.path.join(runtime, "agent", "agent.sock"),
}
sockets = []
for name, path in paths.items():
    if os.path.lexists(path):
        os.unlink(path)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    os.chmod(path, 0o660)
    os.chown(path, -1, 5 if name == "owner" else 6)
    s.listen(8)
    s.setblocking(False)
    sockets.append(s)
print("READY", flush=True)
while True:
    readable, _, _ = select.select([*sockets, 0], [], [], 0.2)
    if 0 in readable:
        if not os.read(0, 1):
            break
    for s in sockets:
        if s in readable:
            while True:
                try:
                    conn, _ = s.accept()
                except BlockingIOError:
                    break
                except OSError:
                    break
                conn.close()
"""


def _temp_base() -> Path:
    # Role UIDs are "other" on the host, so the base must be traversable.
    base = Path(tempfile.mkdtemp(prefix="hearth-iso-test-", dir="/tmp"))
    os.chmod(base, 0o755)
    return base


def _cleanup(path: Path) -> None:
    if not path.exists():
        return
    try:
        manifest = iso._load_manifest(path)
    except iso.IsolationError:
        shutil.rmtree(path, ignore_errors=True)
        return
    try:
        iso.destroy(path)
    except iso.IsolationError:
        if manifest.get("mode") == iso.USERNS_MODE:
            try:
                iso._run_in_user_namespace(
                    iso._with_root_check(lambda: iso._destroy_in_namespace(path), path)
                )
            except iso.IsolationError:
                pass
        else:
            shutil.rmtree(path, ignore_errors=True)


class IsolationEnvironmentTests(unittest.TestCase):
    def require_namespaces(self) -> None:
        if missing := lacking():
            self.skipTest(f"UNVERIFIED, this host lacks: {missing}")

    def test_preflight_reports_host_facts(self) -> None:
        info = iso.preflight()
        self.assertEqual(info["uid"], os.getuid())
        self.assertEqual(info["gid"], os.getgid())
        self.assertIn("userns_prerequisites_ready", info)
        self.assertIn("userns_prerequisites_reasons", info)
        self.assertIn("note", info)
        self.assertIsInstance(info["userns_prerequisites_reasons"], list)

    def test_single_user_layout_modes_and_unverified_separation(self) -> None:
        base = _temp_base()
        root = base / "run"
        try:
            manifest = iso.prepare_single_user(root)
            self.assertEqual(manifest["mode"], iso.SINGLE_USER_MODE)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            expected = {
                "data": 0o700,
                "data/hearth.db": 0o600,
                "runtime": 0o700,
                "runtime/owner": 0o700,
                "runtime/agent": 0o700,
                "owner": 0o700,
                "owner/credential": 0o600,
                "agents": 0o700,
                "agents/agent-a": 0o700,
                "agents/agent-a/credential": 0o600,
                "agents/agent-b": 0o700,
                "agents/agent-b/credential": 0o600,
                "isolation.json": 0o600,
            }
            for relative, mode in expected.items():
                self.assertEqual(
                    stat.S_IMODE((root / relative).stat().st_mode),
                    mode,
                    relative,
                )
            result = iso.verify_separation_single_user(root)
            self.assertEqual(result["status"], "unverified")
            self.assertEqual(result["isolation"], "not isolated (shared UID)")
            self.assertIn("same OS UID", result["reason"])
            self.assertEqual(result["fake_listener"], "not run")
            cli = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "isolation",
                    "verify-separation",
                    "--mode",
                    "single-user",
                    "--root",
                    str(root),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cli.returncode, 2, cli.stderr)
            cli_result = json.loads(cli.stdout)
            self.assertEqual(cli_result["status"], "unverified")
            self.assertEqual(cli_result["isolation"], "not isolated (shared UID)")
            agent_env = iso.show_env(root, "agent")
            self.assertIn("HEARTH_AGENT_SOCKET", agent_env)
            self.assertIn("HEARTH_AGENT_CREDENTIAL_FILE", agent_env)
            self.assertNotIn("HEARTH_DB", agent_env)
            self.assertNotIn("HEARTH_OWNER_SOCKET", agent_env)
            agent_a_env = iso.show_env(root, "agent-a")
            agent_b_env = iso.show_env(root, "agent-b")
            self.assertEqual(agent_env, agent_a_env)
            self.assertEqual(agent_a_env["HEARTH_ISOLATION_ROLE"], "agent-a")
            self.assertEqual(agent_b_env["HEARTH_ISOLATION_ROLE"], "agent-b")
            self.assertTrue(
                agent_a_env["HEARTH_AGENT_CREDENTIAL_FILE"].endswith(
                    "/agents/agent-a/credential"
                )
            )
            self.assertTrue(
                agent_b_env["HEARTH_AGENT_CREDENTIAL_FILE"].endswith(
                    "/agents/agent-b/credential"
                )
            )
            self.assertEqual(
                agent_a_env["HEARTH_AGENT_SOCKET"],
                agent_b_env["HEARTH_AGENT_SOCKET"],
            )
            self.assertNotIn("HEARTH_OWNER_SOCKET", agent_b_env)
            self.assertNotIn("HEARTH_DB", agent_b_env)
            owner_env = iso.show_env(root, "owner")
            self.assertIn("HEARTH_OWNER_SOCKET", owner_env)
            self.assertNotIn("HEARTH_AGENT_SOCKET", owner_env)
        finally:
            if root.exists() and (root / "isolation.json").exists():
                try:
                    iso.destroy(root)
                except iso.IsolationError:
                    shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(base, ignore_errors=True)

    def test_userns_verify_separation_is_verified_or_explicitly_unverified(self) -> None:
        base = _temp_base()
        root = base / "run"
        try:
            result = iso.verify_separation(root, keep=False)
            if result["status"] == "unverified":
                self.assertIn("not verified", result["reason"])
                self.require_namespaces()  # skips only if the host really lacks something
            self.assertEqual(result["status"], "verified", result.get("failed_checks"))
            self.assertEqual(result["failed_checks"], [])
            self.assertEqual(result["cleanup"], {"removed": True})
            self.assertFalse(root.exists())

            mapping = result["mapping"]
            self.assertEqual(
                mapping["inner_roles"],
                {
                    "core": 1, "owner": 2, "agent-a": 3, "agent-b": 4, "ember": 7, "inference": 8,
                },
            )
            self.assertEqual(
                mapping["inner_primary_gids"],
                {
                    "core": 1, "owner": 2, "agent-a": 3, "agent-b": 4, "ember": 7, "inference": 8,
                },
            )
            outer = list(mapping["outer_uids"].values())
            self.assertEqual(len(set(outer)), 6)
            self.assertEqual(len(set(mapping["outer_gids"].values())), 6)
            self.assertEqual(
                set(mapping["outer_uids"].values()),
                set(mapping["outer_gids"].values()),
            )
            self.assertEqual(
                mapping["channel_groups"],
                {
                    "owner": {"gid": 5, "outer_gid": 100004},
                    "agent": {"gid": 6, "outer_gid": 100005},
                    "ember": {"gid": 9, "outer_gid": 100008},
                    "inference": {"gid": 10, "outer_gid": 100009},
                },
            )
            self.assertEqual(
                mapping["supplementary_groups"],
                {
                    "core": [5, 6],
                    "owner": [5, 9],
                    "agent-a": [6],
                    "agent-b": [6],
                    "ember": [6, 10],
                    "inference": [],
                },
            )
            self.assertEqual(
                result["scope"]["real_handshake_authentication"].split()[0],
                "unverified",
            )
            self.assertIn("not Hearth core", result["fake_listener"]["note"])
            self.assertIn(
                "unverified", result["fake_listener"]["real_handshake_authentication"]
            )

            checks = {
                entry["name"]: entry
                for group in result["probe_checks"].values()
                for entry in group
            }
            for name in (
                "agent_a_reads_database",
                "agent_a_reads_owner_credential",
                "agent_a_connects_owner_socket",
                "agent_a_lists_data_dir",
                "agent_a_lists_owner_dir",
                "agent_a_lists_root_dir",
                "agent_a_reads_other_agent_credential",
                "agent_a_lists_other_agent_dir",
                "agent_a_cannot_create_in_agents_root",
                "agent_a_cannot_rename_other_agent_dir",
                "agent_b_reads_database",
                "agent_b_reads_owner_credential",
                "agent_b_connects_owner_socket",
                "agent_b_lists_data_dir",
                "agent_b_lists_owner_dir",
                "agent_b_lists_root_dir",
                "agent_b_reads_other_agent_credential",
                "agent_b_lists_other_agent_dir",
                "agent_b_cannot_create_in_agents_root",
                "agent_b_cannot_rename_other_agent_dir",
                "owner_connects_agent_socket",
                "owner_reads_database",
                "owner_lists_data_dir",
                "owner_reads_agent_a_credential",
                "owner_lists_agent_a_dir",
                "owner_reads_agent_b_credential",
                "owner_lists_agent_b_dir",
                "core_reads_owner_credential",
                "core_reads_agent_a_credential",
                "core_reads_agent_b_credential",
                "core_connects_ember_socket",
                "owner_reads_ember_credential",
                "owner_connects_inference_socket",
                "agent_a_connects_ember_socket",
                "agent_b_connects_inference_socket",
                "ember_reads_database",
                "ember_reads_owner_credential",
                "ember_lists_gateway_state_dir",
                "ember_connects_owner_socket",
                "inference_reads_database",
                "inference_reads_ember_credential",
                "inference_connects_agent_socket",
                "inference_connects_ember_socket",
            ):
                entry = checks[name]
                self.assertEqual(entry["actual"], "denied", (name, entry))
                self.assertEqual(entry.get("errno"), 13, (name, entry))
                self.assertTrue(entry["ok"], (name, entry))
            for name in (
                "agent_a_connects_agent_socket_positive_control",
                "agent_a_reads_own_credential",
                "agent_a_writes_own_dir",
                "agent_b_connects_agent_socket_positive_control",
                "agent_b_reads_own_credential",
                "agent_b_writes_own_dir",
                "owner_connects_owner_socket_positive_control",
                "owner_reads_own_credential",
                "core_reads_database",
                "core_writes_data_dir",
                "owner_connects_ember_socket_positive_control",
                "ember_connects_agent_socket_positive_control",
                "ember_connects_inference_socket_positive_control",
                "inference_connects_inference_socket_positive_control",
            ):
                entry = checks[name]
                self.assertEqual(entry["actual"], "allowed", (name, entry))
                self.assertTrue(entry["ok"], (name, entry))
            self.assertEqual(checks["agent_a_effective_inner_uid"]["actual"], "3")
            self.assertEqual(checks["agent_a_effective_primary_gid"]["actual"], "3")
            self.assertEqual(checks["agent_a_effective_supplementary_groups"]["actual"], "[6]")
            self.assertEqual(checks["agent_b_effective_inner_uid"]["actual"], "4")
            self.assertEqual(checks["agent_b_effective_primary_gid"]["actual"], "4")
            self.assertEqual(checks["agent_b_effective_supplementary_groups"]["actual"], "[6]")

            layout = {entry["name"]: entry for entry in result["layout_checks"]}
            expected_layout = {
                "root": (0, 0, 0o711, "dir"),
                "data_dir": (1, 1, 0o700, "dir"),
                "database": (1, 1, 0o600, "file"),
                "runtime_dir": (1, 1, 0o711, "dir"),
                "runtime_owner_dir": (1, 5, 0o750, "dir"),
                "runtime_agent_dir": (1, 6, 0o750, "dir"),
                "owner_dir": (2, 2, 0o700, "dir"),
                "owner_credential": (2, 2, 0o600, "file"),
                "agents_root": (0, 0, 0o711, "dir"),
                "agent_a_dir": (3, 3, 0o700, "dir"),
                "agent_a_credential": (3, 3, 0o600, "file"),
                "agent_b_dir": (4, 4, 0o700, "dir"),
                "agent_b_credential": (4, 4, 0o600, "file"),
                "owner_socket": (1, 5, 0o660, "socket"),
                "agent_socket": (1, 6, 0o660, "socket"),
                "gateway_state_dir": (2, 2, 0o700, "dir"),
                "ember_dir": (7, 7, 0o700, "dir"),
                "ember_credential": (7, 7, 0o600, "file"),
                "ember_state_dir": (7, 7, 0o700, "dir"),
                "runtime_ember_dir": (7, 9, 0o2750, "dir"),
                "runtime_inference_dir": (8, 10, 0o2750, "dir"),
                "ember_socket": (7, 9, 0o660, "socket"),
                "inference_socket": (8, 10, 0o660, "socket"),
            }
            for name, (uid, gid, mode, kind) in expected_layout.items():
                entry = layout[name]
                self.assertTrue(entry["ok"], (name, entry))
                self.assertEqual(
                    entry["actual"],
                    {
                        "kind": kind,
                        "uid": uid,
                        "gid": gid,
                        "mode": mode,
                        "mode_octal": oct(mode),
                    },
                    name,
                )
        finally:
            if root.exists():
                _cleanup(root)
            shutil.rmtree(base, ignore_errors=True)

    def test_userns_prepare_run_role_cross_namespace_permissions(self) -> None:
        self.require_namespaces()
        base = _temp_base()
        root = base / "run"
        core_proc: subprocess.Popen[str] | None = None
        try:
            manifest = iso.prepare_userns(root)
            self.assertEqual(manifest["mode"], iso.USERNS_MODE)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o711)
            self.assertEqual(stat.S_IMODE((root / "data").stat().st_mode), 0o700)
            # The invoking host user is not the core role and cannot enter data/.
            with self.assertRaises(PermissionError):
                (root / "data" / "hearth.db").stat()

            core_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "isolation",
                    "run-role",
                    "--root",
                    str(root),
                    "--role",
                    "core",
                    "--",
                    sys.executable,
                    "-c",
                    LISTENER_CODE,
                ],
                cwd=REPO_ROOT,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            core_stdout = core_proc.stdout
            core_stderr = core_proc.stderr
            assert core_stdout is not None and core_stderr is not None
            ready = core_stdout.readline().strip()
            if ready != "READY":
                stderr = core_stderr.read()
                self.fail(f"core fake listener did not start: {ready!r} {stderr}")

            probe_code = r"""
import json, os, socket
root = os.environ["HEARTH_ISOLATION_ROOT"]
result = {
    "role": os.environ.get("HEARTH_ISOLATION_ROLE"),
    "uid": os.getuid(),
    "gid": os.getgid(),
    "groups": sorted(os.getgroups()),
    "env": {
        key: key in os.environ
        for key in (
            "HEARTH_DB",
            "HEARTH_AGENT_SOCKET",
            "HEARTH_OWNER_SOCKET",
            "HEARTH_AGENT_CREDENTIAL_FILE",
            "HEARTH_OWNER_CREDENTIAL_FILE",
        )
    },
}
def check_open(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        return ["denied", exc.errno]
    else:
        os.close(fd)
        return ["allowed", None]
def check_list(path):
    try:
        os.listdir(path)
    except OSError as exc:
        return ["denied", exc.errno]
    else:
        return ["allowed", None]
def check_create(path):
    try:
        fd = os.open(
            path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
    except OSError as exc:
        return ["denied", exc.errno]
    else:
        os.close(fd)
        os.unlink(path)
        return ["allowed", None]
result["db"] = check_open(os.path.join(os.environ["HEARTH_DATA_DIR"], "hearth.db"))
result["owner_credential_direct"] = check_open(
    os.path.join(root, "owner", "credential")
)
result["agent_a_credential"] = check_open(
    os.path.join(root, "agents", "agent-a", "credential")
)
result["agent_b_credential"] = check_open(
    os.path.join(root, "agents", "agent-b", "credential")
)
result["agent_a_dir_list"] = check_list(os.path.join(root, "agents", "agent-a"))
result["agent_b_dir_list"] = check_list(os.path.join(root, "agents", "agent-b"))
result["agents_root_create"] = check_create(
    os.path.join(root, "agents", "probe.tmp")
)
agent_credential_file = os.environ.get("HEARTH_AGENT_CREDENTIAL_FILE")
owner_credential_file = os.environ.get("HEARTH_OWNER_CREDENTIAL_FILE")
result["agent_credential_file"] = agent_credential_file
result["owner_credential_file"] = owner_credential_file
result["own_agent_credential"] = (
    check_open(agent_credential_file) if agent_credential_file else None
)
result["own_owner_credential"] = (
    check_open(owner_credential_file) if owner_credential_file else None
)
runtime = os.environ["HEARTH_RUNTIME_DIR"]
paths = {
    "agent_socket": os.path.join(runtime, "agent", "agent.sock"),
    "owner_socket": os.path.join(runtime, "owner", "owner.sock"),
}
for label, path in paths.items():
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(path)
        result[label] = ["allowed", None]
    except OSError as exc:
        result[label] = ["denied", exc.errno]
    finally:
        sock.close()
print(json.dumps(result))
"""

            def run_probe(role: str) -> dict[str, object]:
                completed = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "isolation",
                        "run-role",
                        "--root",
                        str(root),
                        "--role",
                        role,
                        "--",
                        sys.executable,
                        "-c",
                        probe_code,
                    ],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, (role, completed.stderr))
                self.assertEqual(completed.stderr, "", role)
                return json.loads(completed.stdout)

            for agent_name, uid, other_name in (
                ("agent-a", 3, "agent-b"),
                ("agent-b", 4, "agent-a"),
            ):
                agent = run_probe(agent_name)
                self.assertEqual(agent["role"], agent_name)
                self.assertEqual((agent["uid"], agent["gid"]), (uid, uid))
                self.assertEqual(agent["groups"], [6])
                self.assertEqual(
                    agent["agent_credential_file"],
                    str(root / "agents" / agent_name / "credential"),
                )
                self.assertIsNone(agent["owner_credential_file"])
                self.assertEqual(
                    agent["env"],
                    {
                        "HEARTH_DB": False,
                        "HEARTH_AGENT_SOCKET": True,
                        "HEARTH_OWNER_SOCKET": False,
                        "HEARTH_AGENT_CREDENTIAL_FILE": True,
                        "HEARTH_OWNER_CREDENTIAL_FILE": False,
                    },
                )
                self.assertEqual(agent["own_agent_credential"], ["allowed", None])
                self.assertEqual(agent["own_owner_credential"], None)
                self.assertEqual(agent[f"agent_{agent_name[-1]}_credential"], ["allowed", None])
                self.assertEqual(agent[f"agent_{other_name[-1]}_credential"], ["denied", 13])
                self.assertEqual(agent[f"agent_{agent_name[-1]}_dir_list"], ["allowed", None])
                self.assertEqual(agent[f"agent_{other_name[-1]}_dir_list"], ["denied", 13])
                self.assertEqual(agent["db"], ["denied", 13])
                self.assertEqual(agent["owner_credential_direct"], ["denied", 13])
                self.assertEqual(agent["agents_root_create"], ["denied", 13])
                self.assertEqual(agent["agent_socket"], ["allowed", None])
                self.assertEqual(agent["owner_socket"], ["denied", 13])

            owner = run_probe("owner")
            self.assertEqual(owner["role"], "owner")
            self.assertEqual((owner["uid"], owner["gid"]), (2, 2))
            self.assertEqual(owner["groups"], [5, 9])
            self.assertEqual(
                owner["owner_credential_file"],
                str(root / "owner" / "credential"),
            )
            self.assertIsNone(owner["agent_credential_file"])
            self.assertEqual(
                owner["env"],
                {
                    "HEARTH_DB": False,
                    "HEARTH_AGENT_SOCKET": False,
                    "HEARTH_OWNER_SOCKET": True,
                    "HEARTH_AGENT_CREDENTIAL_FILE": False,
                    "HEARTH_OWNER_CREDENTIAL_FILE": True,
                },
            )
            self.assertEqual(owner["own_owner_credential"], ["allowed", None])
            self.assertEqual(owner["db"], ["denied", 13])
            self.assertEqual(owner["owner_credential_direct"], ["allowed", None])
            self.assertEqual(owner["agent_a_credential"], ["denied", 13])
            self.assertEqual(owner["agent_b_credential"], ["denied", 13])
            self.assertEqual(owner["agent_a_dir_list"], ["denied", 13])
            self.assertEqual(owner["agent_b_dir_list"], ["denied", 13])
            self.assertEqual(owner["agent_socket"], ["denied", 13])
            self.assertEqual(owner["owner_socket"], ["allowed", None])

            core = run_probe("core")
            self.assertEqual(core["role"], "core")
            self.assertEqual((core["uid"], core["gid"]), (1, 1))
            self.assertEqual(core["groups"], [5, 6])
            self.assertEqual(
                core["env"],
                {
                    "HEARTH_DB": False,
                    "HEARTH_AGENT_SOCKET": False,
                    "HEARTH_OWNER_SOCKET": False,
                    "HEARTH_AGENT_CREDENTIAL_FILE": False,
                    "HEARTH_OWNER_CREDENTIAL_FILE": False,
                },
            )
            self.assertEqual(core["db"], ["allowed", None])
            self.assertEqual(core["owner_credential_direct"], ["denied", 13])
            self.assertEqual(core["agent_a_credential"], ["denied", 13])
            self.assertEqual(core["agent_b_credential"], ["denied", 13])
        finally:
            if core_proc is not None:
                if core_proc.stdin is not None:
                    try:
                        core_proc.stdin.close()
                    except OSError:
                        pass
                try:
                    core_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    core_proc.terminate()
                    try:
                        core_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        core_proc.kill()
                        core_proc.wait(timeout=5)
                if core_proc.stderr is not None:
                    core_proc.stderr.close()
                if core_proc.stdout is not None:
                    core_proc.stdout.close()
            if root.exists():
                _cleanup(root)
            shutil.rmtree(base, ignore_errors=True)

    def test_run_role_preserves_stdio_and_exit_code_for_all_identities(self) -> None:
        self.require_namespaces()
        base = _temp_base()
        root = base / "run"
        script = r"""
import os, sys
data = sys.stdin.buffer.read()
groups = ",".join(str(group) for group in sorted(os.getgroups()))
header = (
    "role=%s;uid=%d;gid=%d;groups=%s;stdin:"
    % (os.environ.get("HEARTH_ISOLATION_ROLE"), os.getuid(), os.getgid(), groups)
).encode()
sys.stdout.buffer.write(header + data)
sys.stdout.buffer.flush()
sys.stderr.buffer.write(b"stderr:" + data)
sys.stderr.buffer.flush()
raise SystemExit(42)
"""
        payload = b"\x00hearth-stdio\n\xffend"
        expected_roles = (
            ("core", 1, 1, "5,6"),
            ("owner", 2, 2, "5,9"),
            ("agent-a", 3, 3, "6"),
            ("agent-b", 4, 4, "6"),
            ("ember", 7, 7, "6,10"),
            ("inference", 8, 8, ""),
        )
        try:
            iso.prepare_userns(root)
            for role, uid, gid, groups in expected_roles:
                completed = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "isolation",
                        "run-role",
                        "--root",
                        str(root),
                        "--role",
                        role,
                        "--",
                        sys.executable,
                        "-c",
                        script,
                    ],
                    cwd=REPO_ROOT,
                    input=payload,
                    capture_output=True,
                    check=False,
                )
                header = (
                    f"role={role};uid={uid};gid={gid};groups={groups};stdin:"
                ).encode()
                self.assertEqual(completed.returncode, 42, (role, completed.stderr))
                self.assertEqual(completed.stdout, header + payload, role)
                self.assertEqual(completed.stderr, b"stderr:" + payload, role)
        finally:
            if root.exists():
                _cleanup(root)
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
