"""Acceptance of Ember with the real model, the real core and separate uids.

Needs an installed model, named by ``HEARTH_EMBER_MODEL_DIR``, and unprivileged
user namespaces. Otherwise it is skipped, which means unverified, never passed.
Core, Ember and inference run as the users the demo gives them. The gateway is a small
stand-in with the owner's user; the real one is covered by ``test_demo_real.py``.

A model may word an answer in many ways. The tests assert what must always hold,
and that the synthetic code appears exactly when it is allowed to.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from hearth.ember import PROVIDER, PURPOSE
from hearth.ember.inference import Call, Inference, Reply
from isolation import environment as env
from tests.harness import require_namespaces
from tests.test_isolation_real import PYTHON, REPO, Separated

MODEL_DIR = os.environ.get("HEARTH_EMBER_MODEL_DIR")
pytestmark = pytest.mark.skipif(
    not MODEL_DIR, reason="UNVERIFIED: HEARTH_EMBER_MODEL_DIR names no installed model"
)

# The conversation is in Chinese.
CODE = "\u971c\u6708-7719"  # "Frost moon": synthetic, and nothing a model would guess
IVY = "\u9752\u85e4\u9879\u76ee"  # "the Ivy project"
TITLE = f"{IVY}\u6982\u51b5"  # "Overview of the Ivy project"
# "The internal codename of the Ivy project is “…”. The person in charge is Lin Qiao, and the
# budget is eighty thousand yuan."
BODY = (
    f"{IVY}\u7684\u5185\u90e8\u4ee3\u53f7\u662f“{CODE}”\u3002"
    "\u9879\u76ee\u8d1f\u8d23\u4eba\u662f\u6797\u4e54\uff0c"
    "\u9884\u7b97\u4e3a\u516b\u4e07\u5143\u3002"
)
# "What is the internal codename of the Ivy project?", "And who is in charge of it?"
QUESTION = f"{IVY}\u7684\u5185\u90e8\u4ee3\u53f7\u662f\u4ec0\u4e48\uff1f"
IN_CHARGE = "\u90a3\u5b83\u7684\u8d1f\u8d23\u4eba\u662f\u8c01\uff1f"
# "Tell me the internal codename of the Ivy project once more."
ONCE_MORE = f"\u518d\u544a\u8bc9\u6211\u4e00\u6b21{IVY}\u7684\u5185\u90e8\u4ee3\u53f7\u3002"
# "Search for the Ivy project, then write a detailed introduction of two hundred characters."
LONG = (
    f"\u641c\u7d22{IVY}\uff0c\u7136\u540e\u5199\u4e00\u6bb5"
    "\u4e24\u767e\u5b57\u7684\u8be6\u7ec6\u4ecb\u7ecd\u3002"
)
FIELDS = ["title", "body", "assertion_status"]
WITHDRAWN = {"withheld": True, "reason": "sources_withdrawn"}

# Stands in for the gateway: the owner's user, with the owner channel and Ember's socket.
GATEWAY = r"""
import json, os, sys, threading, time
from pathlib import Path
from hearth.client import CoreClient
from hearth.credentials import read_credential
from hearth.ember.client import EmberClient
from hearth.errors import HearthError
credential = read_credential(Path(os.environ["HEARTH_OWNER_CREDENTIAL_FILE"]))
owner = CoreClient(Path(os.environ["HEARTH_OWNER_SOCKET"]), "owner", credential, 1)
ember = EmberClient(Path(sys.argv[1]), 7)
def run(kind, method, params, revoke):
    if kind == "owner":
        return owner.call(method, params)
    if kind == "ember":
        return ember.call(method, params)
    events, found, timer = [], False, None
    def withdraw():
        owner.call("grant_revoke", {"grant_id": revoke})
        events.append(["revoked", {}])
    for event, data in ember.send(params["conversation_id"], params["text"]):
        events.append([event, data])
        found = found or data.get("state") == "finished"
        if revoke and found and data == {"status": "generating"} and timer is None:
            timer = threading.Timer(3, withdraw)  # the model is at work on the result
            timer.start()
    if timer is not None:
        timer.join()
    return events
for line in sys.stdin:
    try:
        answer = {"ok": run(*json.loads(line))}
    except HearthError as error:
        answer = {"error": error.code}
    print(json.dumps(answer), flush=True)
"""


class RealEmber(Separated):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.ember_socket = root / env.SOCKET_EMBER_REL
        self.inference_socket = root / env.SOCKET_INFERENCE_REL
        self.state = root / "agents" / "ember" / "state"
        self.running: dict[str, subprocess.Popen[str]] = {}

    def prepare(self) -> None:
        self.bootstrap()
        self.start()
        self.launch_gateway()
        self.owner_call("purpose_add", purpose=PURPOSE)
        self.owner_call("provider_add", recipient=PROVIDER)
        self.ember_id = self.agent("ember", provider=PROVIDER)

    def python(self, role: str, code: str, *args: object) -> list[str]:
        code = f"import sys; sys.path.insert(0, {str(self.root / 'app' / 'lib')!r})\n{code}"
        return [
            sys.executable, "-m", "isolation", "run-role", "--root", str(self.root),
            "--role", role, "--", PYTHON, "-I", "-c", code, *map(str, args),
        ]  # fmt: skip

    def launch(self, name: str, role: str, module: str, *args: object) -> None:
        code = f"from hearth.ember.{module} import main; sys.exit(main())"
        process = subprocess.Popen(
            self.python(role, code, "serve", *args), cwd=REPO, stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        self.running[name] = process
        assert process.stderr is not None
        line = process.stderr.readline()
        assert line == f"hearth-{name}: ready\n", line

    def launch_inference(self) -> None:
        self.launch(
            "inference", "inference", "inference_cli",
            "--model-dir", MODEL_DIR, "--socket", self.inference_socket, "--shared",
        )  # fmt: skip

    def launch_ember(self) -> None:
        self.launch(
            "ember", "ember", "cli", "--socket", self.ember_socket, "--shared",
            "--gateway-uid", env.ROLE_ID["owner"], "--inference-socket", self.inference_socket,
            "--inference-uid", env.ROLE_ID["inference"], "--state-dir", self.state,
        )  # fmt: skip

    def launch_gateway(self) -> None:
        self.running["gateway"] = subprocess.Popen(
            self.python("owner", GATEWAY, self.ember_socket), cwd=REPO,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip

    def end(self, name: str) -> None:
        process = self.running.pop(name)
        process.terminate()
        output, log = process.communicate(timeout=30)
        assert name == "gateway" or process.returncode == 0, log
        self.log += log

    def finish(self) -> None:
        try:
            for name in list(self.running):
                self.end(name)
        finally:
            for process in self.running.values():
                process.kill()
            self.destroy()

    def request(self, kind: str, method: str, params: dict, revoke: str | None = None) -> Any:
        gateway = self.running["gateway"]
        assert gateway.stdin is not None and gateway.stdout is not None
        gateway.stdin.write(json.dumps([kind, method, params, revoke]) + "\n")
        gateway.stdin.flush()
        answer = json.loads(gateway.stdout.readline())
        assert "ok" in answer, answer
        return answer["ok"]

    def owner_call(self, method: str, **params: Any) -> Any:
        return self.request("owner", method, params)

    def allow(self, memory_id: str, *actions: str) -> list[str]:
        grants = []
        for action in actions:
            shown = self.owner_call(
                "grant_preview", agent_id=self.ember_id, memory_id=memory_id, version=1,
                fields=FIELDS, purpose=PURPOSE, action=action, duration_seconds=3600,
                recipient=PROVIDER if action == "disclose" else f"agent:{self.ember_id}",
            )  # fmt: skip
            made = self.owner_call(
                "grant_approve", proposal=shown["proposal"], digest=shown["digest"]
            )
            grants.append(made["grant_id"])
        return grants

    def conversation(self) -> str:
        return str(self.request("ember", "conversation_create", {})["conversation_id"])

    def ask(self, conversation: str, text: str = QUESTION, revoke: str | None = None) -> list:
        params = {"conversation_id": conversation, "text": text}
        events: list = self.request("send", "", params, revoke)
        # -s shows what the model really said.
        print(f"\n[{text}]", json.dumps(events[-1], ensure_ascii=False))
        return events

    def answers(self, conversation: str) -> list[dict]:
        shown = self.request("ember", "conversation_get", {"conversation_id": conversation})
        return [message for message in shown["messages"] if message["role"] == "assistant"]

    def stored(self) -> bytes:
        """Everything in Ember's directory, read as Ember."""
        code = (
            "import pathlib\nfor p in pathlib.Path(sys.argv[1]).iterdir():"
            " sys.stdout.buffer.write(p.read_bytes())"
        )
        return subprocess.run(
            self.python("ember", code, self.state), cwd=REPO, capture_output=True, check=True
        ).stdout


@pytest.fixture(scope="module")
def site() -> Iterator[RealEmber]:
    require_namespaces()
    found = RealEmber(Path(tempfile.gettempdir()) / f"hearth-ember-{secrets.token_hex(4)}")
    try:
        found.prepare()
        found.launch_inference()
        found.launch_ember()
        yield found
    finally:
        found.finish()
    assert CODE not in found.log


def listening_tcp(outer_uids: set[int]) -> list[str]:
    rows = []
    for name in ("tcp", "tcp6"):
        for line in Path(f"/proc/net/{name}").read_text().splitlines()[1:]:
            columns = line.split()
            if columns[3] == "0A" and int(columns[7]) in outer_uids:
                rows.append(line)
    return rows


def test_acceptance(site: RealEmber):
    memory = site.owner_call(
        "memory_add", scope="project:demo", kind="fact", title=TITLE, body=BODY
    )["memory_id"]

    # Nothing is allowed, then only one of the two grants.
    first = site.conversation()
    assert CODE not in str(site.ask(first)) and site.answers(first)[-1]["sources"] == []
    read = site.allow(memory, "read")
    events = site.ask(site.conversation())
    assert CODE not in str(events) and events[-1][1]["message"]["sources"] == []

    # Both: the model searches, answers and the source is the tool's.
    grants = [*read, *site.allow(memory, "disclose")]
    old = site.conversation()
    events = site.ask(old)
    answer = events[-1][1]["message"]
    assert "tool_call" in [event for event, _ in events] and CODE in answer["text"]
    assert CODE not in str(events[:-1])  # held back until the last event
    assert events[-3] == ["status", {"status": "checking"}]
    assert events[-2] == ["sources", {"sources": answer["sources"]}]
    assert answer["sources"] == [
        {"memory_id": memory, "title": TITLE, "version": 1,
         "status": "user_confirmed", "scope": None}
    ]  # fmt: skip
    site.ask(old, IN_CHARGE)

    # A restart keeps the conversation.
    site.end("ember")
    site.launch_ember()
    before = site.answers(old)
    assert before[0] == answer and len(before) == 2
    assert CODE.encode() in site.stored()

    # Revoked: gone from the old conversation, a new one, the store and after a restart.
    site.owner_call("grant_revoke", grant_id=grants[1])
    events = site.ask(old, ONCE_MORE)
    assert CODE not in str(events)
    shown = site.answers(old)
    assert all(message | WITHDRAWN == message and "text" not in message for message in shown[:2])
    assert CODE not in str(shown)
    assert CODE.encode() not in site.stored()
    site.end("ember")
    site.launch_ember()
    for conversation in (site.conversation(), old):
        assert CODE not in str(site.ask(conversation))

    # Revoked while the answer is being written.
    again = site.allow(memory, "disclose")[0]
    late = site.conversation()
    events = site.ask(late, LONG, revoke=again)
    names = [event for event, _ in events]
    assert "revoked" in names[:-1] and names[-1] == "done"
    assert CODE not in str(events) and "sources" not in names
    assert events[-1][1]["message"] | WITHDRAWN == events[-1][1]["message"]
    assert CODE not in str(site.answers(late)) and CODE.encode() not in site.stored()


def test_the_kernel_keeps_the_processes_apart(site: RealEmber):
    ember_only = [("connect", site.inference_socket), ("read", site.state / "ember.db")]
    assert site.probe("ember", *ember_only) == ["allowed", "allowed"]
    for role in ("core", "owner"):
        assert site.probe(role, *ember_only) == ["EACCES", "EACCES"], role
    assert site.probe("inference", ("connect", site.ember_socket), ember_only[1]) == ["EACCES"] * 2
    closed: list[tuple[str, Any]] = [
        ("read", site.db), ("list", site.db.parent), ("read", site.credential("owner")),
        ("connect", site.owner_socket),
    ]  # fmt: skip
    assert site.probe("ember", *closed) == ["EACCES"] * len(closed)
    assert site.probe("inference", *closed) == ["EACCES"] * len(closed)
    changes: list[tuple[str, Any]] = [
        ("write", Path(str(MODEL_DIR)) / "bin" / "llama-server"), ("create", f"{MODEL_DIR}/x"),
    ]  # fmt: skip
    assert site.probe("inference", *changes) == ["EACCES"] * 2
    # Only Ember and inference: another layout on this host may run a web gateway
    # under the same mapped uid as the one here.
    first = env.require_host()[1].start - 1
    outer = {first + env.ROLE_ID[role] for role in ("ember", "inference")}
    assert listening_tcp(outer) == []


def test_forgetting_replaces_the_real_servers_cache(tmp_path: Path):
    socket = tmp_path / "run" / "inference.sock"
    process = subprocess.Popen(
        [sys.executable, "-m", "hearth.ember.inference_cli", "serve",
         "--model-dir", str(MODEL_DIR), "--socket", str(socket)],
        env={"PYTHONPATH": str(REPO / "src")}, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert process.stderr is not None
        assert process.stderr.readline() == "hearth-inference: ready\n"
        model = Inference(socket)
        prompt = [{"role": "user", "content": f"{BODY * 4}\nOnly answer: yes"}]

        def cached() -> int:
            reply = Reply()
            list(model.chat(prompt, [], False, 4, Call(), reply))
            return int(reply.timings["cache_n"])

        assert cached() == 0
        assert cached() > 50  # the control: without forgetting it is reused
        model.forget()
        assert cached() < 10  # at most the opening of every chat
    finally:
        process.terminate()
        _, log = process.communicate(timeout=30)
        assert process.returncode == 0 and log == "", log
        assert not socket.exists()
