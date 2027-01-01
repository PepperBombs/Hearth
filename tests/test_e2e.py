"""End to end over real processes: the core, MCP stdio servers and the owner command.

Every ``async with session(...)`` starts a new server process and ends it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters
from mcp_types import TextContent

from hearth.client import CoreClient
from tests.harness import SRC, CoreProcess
from tests.history import old_claim

PURPOSE = "project handover"
SCOPE = "project:hearth"
BODY = "Project decision: use local storage"
SECRET = "Private decision: synthetic secret content"
MISSING = "mem_" + "f" * 32
PROVIDER = "provider:lab"  # declared behind every agent of the lab


class Lab:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.db = root / "data" / "hearth.db"
        self.core = CoreProcess(self.db.parent, root / "run")
        self.owner_file = root / "owner.credential"

    def initialize(self) -> None:
        self.core.init(self.owner_file)
        self.core.start()
        self.owner("purpose-add", PURPOSE)
        self.owner("provider-add", PROVIDER)

    def command(self, *args: str, credential: Path | None = None, stdin: str = ""):
        env = {
            "PATH": os.environ["PATH"],
            "PYTHONPATH": SRC,
            "PYTHONUTF8": "1",
            "HEARTH_OWNER_SOCKET": str(self.core.owner_socket),
            "HEARTH_OWNER_CREDENTIAL_FILE": str(credential or self.owner_file),
        }
        return subprocess.run(
            [sys.executable, "-m", "hearth.owner_cli", *args],
            env=env, input=stdin, capture_output=True, text=True, timeout=30,
        )  # fmt: skip

    def owner(self, *args: str, stdin: str = ""):
        done = self.command(*args, stdin=stdin)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout) if done.stdout.strip() else None

    def agent(self, name: str, *extra: str) -> tuple[str, Path]:
        path = self.root / f"{name}.credential"
        created = self.owner(
            "agent-add", "--name", name, "--provider", PROVIDER, "--credential-out", str(path),
            *extra,
        )  # fmt: skip
        return created["agent_id"], path

    def approve(self, *args: str) -> tuple[dict, str]:
        done = self.command("grant-approve", *args, stdin="approve\n")
        assert done.returncode == 0, done.stderr
        decoder = json.JSONDecoder()
        shown, end = decoder.raw_decode(done.stdout)
        return shown["approve"], json.loads(done.stdout[end:])["grant_id"]

    def share(self, agent_id: str, memory: str, *fields: str, seconds: int = 3600) -> list[str]:
        """Both approvals that an agent needs: reading, and disclosing to its provider."""
        terms = ["--agent", agent_id, "--memory", memory, "--version", "1", "--purpose", PURPOSE,
                 "--expires-in", str(seconds)]  # fmt: skip
        terms += [item for field in fields for item in ("--field", field)]
        disclose = ("--action", "disclose", "--recipient", PROVIDER)
        return [self.approve(*terms)[1], self.approve(*terms, *disclose)[1]]

    def owner_client(self) -> CoreClient:
        return CoreClient(self.core.owner_socket, "owner", self.owner_file.read_text().strip())

    @asynccontextmanager
    async def session(self, credential: Path):
        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "hearth.mcp_server"],
            env={
                "PYTHONPATH": SRC,
                "HEARTH_AGENT_SOCKET": str(self.core.agent_socket),
                "HEARTH_AGENT_CREDENTIAL_FILE": str(credential),
            },
        )
        async with Client(server) as client:
            yield client


async def call(client: Client, tool: str, **arguments) -> tuple[bool, dict]:
    result = await client.call_tool(tool, arguments)
    content = result.content[0]
    assert isinstance(content, TextContent)
    assert json.loads(content.text) == result.structured_content
    return result.is_error, result.structured_content


async def ok(client: Client, tool: str, **arguments) -> dict:
    failed, payload = await call(client, tool, **arguments)
    assert not failed, payload
    return payload


async def refused(client: Client, tool: str, **arguments) -> dict:
    failed, payload = await call(client, tool, **arguments)
    assert failed, payload
    payload.pop("request_id")
    return payload


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    lab = Lab(tmp_path)
    lab.initialize()
    return lab


def add_private(lab: Lab) -> str:
    return lab.owner(
        "memory-add", "--scope", SCOPE, "--kind", "decision", "--title", "Private decision",
        "--body-file", "-", stdin=SECRET,
    )["memory_id"]  # fmt: skip


def test_share_read_revoke_and_restart(lab: Lab) -> None:
    a_id, a = lab.agent("agent-a", "--propose-scope", SCOPE)
    b_id, b = lab.agent("agent-b", "--may-request-access")
    private = add_private(lab)
    decision: dict[str, Any] = {"kind": "decision", "title": "Storage plan", "body": BODY}
    # Written by A when agents could still write.
    shared, kept = (old_claim(lab.db, a_id, scope=SCOPE, **decision) for _ in range(2))

    async def write() -> None:
        async with lab.session(a) as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert tools == {
                "memory_get", "memory_search", "memory_list",
                "memory_propose", "memory_propose_update",
            }  # fmt: skip
            for assertion in ({}, {"assertion": "user_confirmed"}):
                written = await refused(
                    client, "memory_add", scope=SCOPE, **decision, **assertion
                )
                assert written["error"]["code"] == "propose_instead"
            confirm = await refused(
                client, "memory_propose", scope=SCOPE, **decision, assertion="user_confirmed"
            )
            assert confirm["error"]["code"] == "invalid_request"
            for name in ("grant_approve", "grant-approve", "memory_confirm", "proposal_approve"):
                attempt = await refused(client, name, agent=b_id, memory=shared)
                assert attempt["error"]["code"] == "forbidden"

    anyio.run(write)
    assert {row["asserted_status"] for row in lab.owner("memory-history", shared)} == {
        "agent_claim"
    }

    # The owner command rejects both agents' credentials, for themselves or each other.
    for credential in (a, b):
        done = lab.command(
            "grant-approve", "--agent", b_id, "--memory", shared, "--version", "1", "--field",
            "body", "--purpose", PURPOSE, "--expires-in", "60",
            credential=credential, stdin="approve\n",
        )  # fmt: skip
        assert done.returncode == 1 and "unauthenticated" in done.stderr
    assert lab.owner("grants") == []

    read = {"version": 1, "fields": ["body"], "purpose": PURPOSE}

    async def before_approval() -> str:
        async with lab.session(b) as client:
            errors = [
                await refused(client, "memory_get", memory_id=item, **read)
                for item in (shared, private, MISSING)
            ]
            assert errors[0] == errors[1] == errors[2]
            asked = await ok(client, "access_request", memory_id=shared, **read)
            await refused(client, "memory_get", memory_id=shared, **read)
            return asked["access_request_id"]

    request = anyio.run(before_approval)
    assert lab.command("grant-approve", "--request", request, stdin="no\n").returncode != 0
    assert lab.owner("grants") == []
    shown, grant = lab.approve("--request", request)
    assert (shown["recipient"], shown["version"]) == (f"agent:{b_id}", 1)
    assert shown["purpose"] == PURPOSE and shown["expires_at"]
    assert shown["content"] == {"body": BODY} and shown["still_needed"] == ["disclose"]

    async def reading_alone() -> None:
        async with lab.session(b) as client:
            await refused(client, "memory_get", memory_id=shared, **read)

    anyio.run(reading_alone)
    shown, disclosed = lab.approve(
        "--agent", b_id, "--memory", shared, "--version", "1", "--field", "body",
        "--purpose", PURPOSE, "--expires-in", "3600",
        "--action", "disclose", "--recipient", PROVIDER,
    )  # fmt: skip
    assert shown["still_needed"] == []
    kept_grants = lab.share(b_id, kept, "title")

    async def after_approval() -> None:
        async with lab.session(b) as client:
            got = await ok(client, "memory_get", memory_id=shared, **read)
            assert got["fields"] == {"body": BODY} and got["version"] == 1
            hits = await ok(client, "memory_search", query="decision", purpose=PURPOSE)
            assert [item["memory_id"] for item in hits["items"]] == [shared]
            assert hits["total"] == 1
            for tool, extra in (("memory_search", {"query": "secret"}), ("memory_list", {})):
                assert private not in str(await ok(client, tool, purpose=PURPOSE, **extra))
            wider = {**read, "fields": ["body", "title"]}
            await refused(client, "memory_get", memory_id=shared, **wider)
            await refused(client, "memory_get", memory_id=shared, **{**read, "purpose": "other"})
            await refused(
                client, "memory_disclose", memory_id=shared, recipient=f"agent:{a_id}", **read
            )
            # Naming another identity is refused and changes nothing.
            for field in ("agent_id", "user_id", "caller"):
                spoof = await refused(
                    client, "memory_get", memory_id=shared, **read, **{field: a_id}
                )
                assert spoof["error"]["code"] == "invalid_request"

    anyio.run(after_approval)

    async def update_then_revoke() -> None:
        async with lab.session(b) as reader:
            old_claim(lab.db, a_id, memory_id=shared, **{**decision, "body": "A new decision"})
            await refused(reader, "memory_get", memory_id=shared, **{**read, "version": 2})
            await ok(reader, "memory_get", memory_id=shared, **read)
            await anyio.to_thread.run_sync(lab.owner, "grant-revoke", grant)
            await refused(reader, "memory_get", memory_id=shared, **read)
            gone = await ok(reader, "memory_search", query="decision", purpose=PURPOSE)
            assert gone["total"] == 0

    anyio.run(update_then_revoke)
    lab.core.stop()
    lab.core.start()

    async def after_restart() -> None:
        async with lab.session(b) as client:
            await refused(client, "memory_get", memory_id=shared, **read)
            still = await ok(
                client, "memory_get", memory_id=kept, version=1, fields=["title"], purpose=PURPOSE
            )
            assert still["fields"] == {"title": "Storage plan"}

    anyio.run(after_restart)
    history = lab.owner("memory-history", shared)
    assert [row["body"] for row in history] == [BODY, "A new decision"]
    states = {row["grant_id"]: row["state"] for row in lab.owner("grants")}
    assert states == {
        grant: "revoked", disclosed: "active", **dict.fromkeys(kept_grants, "active"),
    }  # fmt: skip

    audit = lab.owner("audit")
    reasons = {(row["actor_id"], row["action"], row["result"], row["reason"]) for row in audit}
    assert (a_id, "tool.call", "denied", "tool_not_available") in reasons
    assert (a_id, "memory.add", "denied", "direct_write_removed") in reasons
    # Refused at the handshake, before any owner method could be named.
    for agent_id in (a_id, b_id):
        wrong = (agent_id, "session.start", "denied", "agent_credential_on_wrong_channel")
        assert wrong in reasons
    assert (b_id, "memory.read.deliver", "released", "grant_valid") in reasons
    assert (b_id, "memory.read.prepare", "denied", "grant_revoked") in reasons
    assert (b_id, "memory.read.prepare", "denied", "version_not_granted") in reasons
    dump = json.dumps(audit, ensure_ascii=False)
    for text in (BODY, SECRET, "Storage plan", "secret"):
        assert text not in dump
    for path in (a, b, lab.owner_file):
        token = path.read_text().strip()
        assert token not in dump and token.encode() not in lab.db.read_bytes()


def test_private_record_is_not_inferable_over_mcp(lab: Lab) -> None:
    _, b = lab.agent("agent-b")
    private = add_private(lab)

    async def observe() -> list:
        async with lab.session(b) as client:
            seen = [
                await refused(
                    client, "memory_get", memory_id=private, version=1, fields=["body"],
                    purpose=PURPOSE,
                )
            ]  # fmt: skip
            for tool, extra in (("memory_search", {"query": "decision"}), ("memory_list", {})):
                page = await ok(client, tool, purpose=PURPOSE, **extra)
                page.pop("request_id")
                seen.append(page)
            return seen

    present = anyio.run(observe)
    lab.owner("memory-delete", private)
    assert anyio.run(observe) == present


def test_grant_expires_in_a_running_session(lab: Lab) -> None:
    b_id, b = lab.agent("agent-b")
    memory = add_private(lab)
    lab.share(b_id, memory, "body", seconds=4)
    deadline = time.monotonic() + 4
    read = {"memory_id": memory, "version": 1, "fields": ["body"], "purpose": PURPOSE}

    async def run() -> None:
        async with lab.session(b) as client:
            await ok(client, "memory_get", **read)
            await anyio.sleep(max(0, deadline - time.monotonic()) + 0.2)
            await refused(client, "memory_get", **read)

    anyio.run(run)


def test_server_refuses_to_start_with_an_owner_credential(lab: Lab) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "hearth.mcp_server"],
        env={
            "PYTHONPATH": SRC,
            "HEARTH_AGENT_SOCKET": str(lab.core.agent_socket),
            "HEARTH_AGENT_CREDENTIAL_FILE": str(lab.owner_file),
        },
        input="", capture_output=True, text=True, timeout=30,
    )  # fmt: skip
    assert done.returncode == 1 and done.stdout == ""
    assert "unauthenticated" in done.stderr


def test_approval_screen_escapes_terminal_control(lab: Lab) -> None:
    b_id, _ = lab.agent("agent-b")
    memory = lab.owner(
        "memory-add", "--scope", SCOPE, "--kind", "fact", "--title", "t", "--body-file", "-",
        stdin="a\x1b[2J\u202eb\x9bc",
    )["memory_id"]  # fmt: skip
    done = lab.command(
        "grant-approve", "--agent", b_id, "--memory", memory, "--version", "1", "--field", "body",
        "--purpose", PURPOSE, "--expires-in", "60", stdin="no\n",
    )  # fmt: skip
    for char in "\x1b\u202e\x9b":
        assert char not in done.stdout
    assert "\\u202e" in done.stdout


def test_stopping_older_grants_says_which_ones(lab: Lab) -> None:
    """Only those of the memory that the text becomes a version of, and nothing silently."""
    a_id, _ = lab.agent("agent-a", "--propose-scope", SCOPE)
    b_id, _ = lab.agent("agent-b")
    memory = lab.owner(
        "memory-add", "--scope", SCOPE, "--kind", "fact", "--title", "Same", "--body-file", "-",
        stdin="old",
    )["memory_id"]  # fmt: skip
    grants = lab.share(b_id, memory, "body")
    agent = CoreClient(
        lab.core.agent_socket, "agent", (lab.root / "agent-a.credential").read_text().strip()
    )
    text = {"scope": SCOPE, "kind": "fact", "title": "Same", "body": "new"}
    agent.call("memory_propose", text)
    (row,) = lab.owner("proposals")
    approve = ("proposal-approve", row["proposal_id"], "--stop-older-grants")
    done = lab.command(*approve, stdin="approve\n")
    assert done.returncode != 0 and "would stop nothing" in done.stderr
    assert lab.owner("proposals")[0]["state"] == "pending"
    done = lab.command(*approve, "--next-version-of", memory, stdin="approve\n")
    assert done.returncode == 0, done.stderr
    shown, end = json.JSONDecoder().raw_decode(done.stdout)
    assert shown["approve"]["older_grants_stopped"] == grants
    assert shown["approve"]["older_grants_kept_on_their_version"] == []
    assert json.loads(done.stdout[end:])["revoked_grants"] == grants
