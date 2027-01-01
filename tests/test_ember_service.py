"""Ember's processes, sockets, files and client of the model server.

The HTTP server here is a STUB with canned replies, used only to test parsing.
"""

from __future__ import annotations

import dataclasses
import http.server
import json
import os
import socket
import socketserver
import stat
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from hearth.ember import inference_cli, setup, sockets
from hearth.ember.client import EmberClient
from hearth.ember.inference import Call, Inference, Reply
from hearth.ember.server import EmberServer
from hearth.ember.store import Store, StoreError
from hearth.errors import HearthError
from hearth.wire import Disconnected, Wire
from tests.conftest import error_code
from tests.ember_site import ANSWER, SECRET, EmberSite, blocked, search
from tests.harness import SRC, wait_until

# -- the gateway's socket --------------------------------------------------------------


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[EmberSite, EmberClient, Path]]:
    """The real server and client around Ember with the stub model."""
    site = EmberSite(tmp_path)
    path = tmp_path / "sock" / "ember.sock"
    sockets.prepare(path, False)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    listener.listen(16)
    server = EmberServer(site.ember, listener, os.geteuid())
    ready = threading.Event()
    thread = threading.Thread(target=server.run, args=(ready.set,), daemon=True)
    thread.start()
    assert ready.wait(5)
    yield site, EmberClient(path), path
    server.stop()
    thread.join(15)
    assert not thread.is_alive()


def raw(path: Path) -> Wire:
    sock = socket.socket(socket.AF_UNIX)
    sock.connect(str(path))
    return Wire(sock)


def test_events_and_history_over_the_socket(served):
    site, client, _ = served
    site.allow()
    conversation = client.call("conversation_create")["conversation_id"]
    site.model.script = [lambda _: [search("codename")], ANSWER]
    events = list(client.send(conversation, "The codename?"))
    assert events[-1][0] == "done"
    shown = client.call("conversation_get", {"conversation_id": conversation})
    assert shown["messages"][-1] == events[-1][1]["message"] and not shown["busy"]
    assert client.call("health")["status"] == "ok"
    client.call("conversation_delete", {"conversation_id": conversation})
    assert client.call("conversation_list") == {"items": [], "next_cursor": None}


def test_closing_the_stream_cancels(served):
    site, client, _ = served
    conversation = client.call("conversation_create")["conversation_id"]
    site.model.script = [lambda call: blocked(call, threading.Event(), "One")]
    stream = client.send(conversation, "?")
    while next(stream)[0] != "delta":
        pass
    stream.close()

    def last() -> dict:
        return client.call("conversation_get", {"conversation_id": conversation})

    wait_until(lambda: not last()["busy"])
    assert last()["messages"][-1]["stop_reason"] == "cancelled"


@pytest.mark.parametrize(
    "method, params",
    [
        ("memory_get", {}),
        ("grant_approve", {}),
        ("stop", {}),
        ("send", {"conversation_id": "conv_" + "0" * 32, "text": "x", "context": "extra"}),
        ("send", {"conversation_id": "conv_" + "0" * 32, "text": "x" * 4001}),
        ("conversation_get", {"conversation_id": "../x"}),
    ],
)
def test_nothing_but_the_listed_methods_and_parameters(served, method: str, params: dict):
    assert error_code(served[1].call, method, params) == "invalid_request"


def test_other_peers_and_malformed_openings_are_refused(served, tmp_path: Path):
    site, _, path = served
    assert error_code(EmberClient(path, os.geteuid() + 1).call, "health") == "unavailable"
    for hello in ({"protocol": 2}, {"protocol": 1, "credential": "x"}, {"protocol": True}):
        wire = raw(path)
        wire.send(hello, 5)
        assert wire.receive(5)["ok"] is False
        wire.close()
    server = EmberServer(site.ember, socket.socket(), os.geteuid() + 1)
    ours, theirs = socket.socketpair()
    server._accept(theirs)
    with pytest.raises((Disconnected, OSError)):
        Wire(ours).receive(5)


# -- processes ---------------------------------------------------------------------------


def command(*args: str) -> list[str]:
    return [sys.executable, "-m", "hearth.ember.cli", *args]


def test_the_service_process(tmp_path: Path):
    """Start, health, single instance and stop. Without a model server it degrades."""
    site = EmberSite(tmp_path)
    site.allow()
    conversation = site.conversation()
    answer = site.ask(conversation)
    site.store.close()
    token = tmp_path / "ember.credential"
    token.write_text(site.ember_token)
    token.chmod(0o600)
    path = tmp_path / "run" / "ember.sock"
    environment = {
        "PYTHONPATH": SRC, "HEARTH_AGENT_SOCKET": str(site.core.agent_socket),
        "HEARTH_AGENT_CREDENTIAL_FILE": str(token),
    }  # fmt: skip
    serve = command(
        "serve", "--socket", str(path), "--state-dir", str(site.state),
        "--inference-socket", str(tmp_path / "none.sock"),
    )  # fmt: skip
    process = subprocess.Popen(serve, env=environment, stderr=subprocess.PIPE, text=True)
    try:
        assert process.stderr is not None
        assert process.stderr.readline() == "hearth-ember: ready\n"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        client = EmberClient(path)
        shown = client.call("conversation_get", {"conversation_id": conversation})
        assert shown["messages"][-1] == answer
        with pytest.raises(HearthError, match="model"):
            list(client.send(conversation, SECRET))
        done = subprocess.run(
            command("health", "--socket", str(path)), env=environment, capture_output=True
        )
        assert done.returncode == 1 and json.loads(done.stdout)["status"] == "degraded"
        second = subprocess.run(serve, env=environment, capture_output=True, text=True)
        assert second.returncode == 1 and "another Ember" in second.stderr
        assert client.call("health")["core"] == {"state": "ok"}  # the first one still serves
        process.terminate()
        _, log = process.communicate(timeout=20)
        assert process.returncode == 0 and log == "" and not path.exists()
    finally:
        process.kill()
        process.wait()


def test_ember_loads_no_part_of_the_core_or_the_owner():
    code = "import sys, hearth.ember.cli, hearth.ember.inference_cli; print(*sys.modules)"
    done = subprocess.run(
        [sys.executable, "-c", code], env={"PYTHONPATH": SRC}, capture_output=True, text=True
    )
    loaded = set(done.stdout.split())
    assert "hearth.ember.agent" in loaded
    assert not loaded & {
        "hearth.storage", "hearth.core", "hearth.policy", "hearth.agent_service",
        "hearth.owner_service", "hearth.owner_cli", "hearth.dispatch", "hearth.server",
    }  # fmt: skip


def test_the_state_directory_must_be_private(tmp_path: Path):
    tmp_path.chmod(0o755)
    with pytest.raises(StoreError):
        Store(tmp_path)


@pytest.mark.parametrize(
    "mode, shared, umask", [(0o700, False, 0o177), (0o2750, True, 0o117), (0o2710, True, 0o117)]
)
def test_socket_directories(tmp_path: Path, mode: int, shared: bool, umask: int):
    directory = tmp_path / "d"
    directory.mkdir()
    directory.chmod(mode)
    assert sockets.prepare(directory / "x.sock", shared) == umask
    for wrong in (0o755, 0o750, 0o2770, 0o777):
        directory.chmod(wrong)
        with pytest.raises(sockets.SocketRefusal):
            sockets.prepare(directory / "x.sock", shared)
    directory.chmod(mode)
    (directory / "x.sock").write_text("a file")
    with pytest.raises(sockets.SocketRefusal):
        sockets.prepare(directory / "x.sock", shared)


# -- the model server's client -----------------------------------------------------------


class _Http(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("local", 0)


@pytest.fixture
def stub_http(tmp_path: Path) -> Iterator[tuple[Inference, dict]]:
    canned: dict = {"status": 200, "events": [], "hold": None, "bodies": []}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:
            self.send_response(canned["status"])
            self.end_headers()

        def do_POST(self) -> None:
            canned["bodies"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(canned["status"])
            self.end_headers()
            for event in canned["events"]:
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
            if canned["hold"] is not None:
                canned["hold"].wait(20)
            self.wfile.write(b"data: [DONE]\n\n")

    server = _Http(str(tmp_path / "stub.sock"), Handler)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    yield Inference(tmp_path / "stub.sock"), canned
    if canned["hold"] is not None:
        canned["hold"].set()
    server.shutdown()
    server.server_close()


def event(finish: str | None = None, **delta) -> dict:
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def chat(model: Inference, call: Call | None = None) -> tuple[list[str], Reply]:
    reply = Reply()
    return list(model.chat([], [], True, 5, call or Call(), reply)), reply


def test_streamed_text_and_tool_calls_are_assembled(stub_http):
    model, canned = stub_http

    def piece(**function) -> dict:
        return event(tool_calls=[{"index": 0, "function": function}])

    canned["events"] = [
        event(content="Let "), event(content="me "), piece(name="memory_search", arguments='{"qu'),
        piece(arguments='ery": "codename"}'), event("tool_calls"),
    ]  # fmt: skip
    pieces, reply = chat(model)
    assert pieces == ["Let ", "me "] and reply.finish == "tool_calls"
    assert reply.calls == [{"name": "memory_search", "arguments": '{"query": "codename"}'}]
    model.forget()
    assert canned["bodies"][0]["cache_prompt"] and not canned["bodies"][1]["cache_prompt"]


def test_failures_of_the_model_server(stub_http, tmp_path: Path):
    model, canned = stub_http
    canned["events"] = [event(content="Half")]
    assert error_code(chat, model) == "model_unavailable"  # it ended without a reason
    canned["events"] = [{"error": {"message": SECRET}}]
    assert error_code(chat, model) == "model_unavailable"
    for status, code, state in ((400, "limit_exceeded", "unavailable"),
                                (503, "model_unavailable", "loading")):  # fmt: skip
        canned["status"] = status
        assert error_code(chat, model) == code and model.state() == state
    assert Inference(tmp_path / "none.sock").state() == "unavailable"
    assert Inference(tmp_path / "stub.sock", os.geteuid() + 1).state() == "unavailable"


def test_abort_ends_a_silent_call(stub_http):
    model, canned = stub_http
    canned["hold"] = threading.Event()
    call = Call()
    threading.Timer(0.2, call.abort).start()
    assert chat(model, call)[0] == []
    before = Call()
    before.abort()
    assert chat(model, before)[0] == []


# -- installation ------------------------------------------------------------------------


def test_only_the_pinned_file_is_kept(tmp_path: Path):
    origin = tmp_path / "origin"
    origin.write_bytes(b"synthetic")
    good = setup.Download(origin.as_uri(), "file", 9, setup._digest(origin))
    kept = tmp_path / "kept"
    kept.mkdir()
    for wrong in (
        setup.Download(good.url, "file", 9, "0" * 64),
        setup.Download(good.url, "file", 8, good.sha256),
        setup.Download((tmp_path / "none").as_uri(), "file", 9, good.sha256),
    ):
        with pytest.raises(setup.SetupError):
            setup._fetch(wrong, kept)
        assert not list(kept.iterdir())
    assert setup._fetch(good, kept).read_bytes() == b"synthetic"
    (kept / "file").write_bytes(b"replaced!")
    assert setup._fetch(good, kept).read_bytes() == b"synthetic"


def test_a_server_of_another_version_or_origin_is_not_used(tmp_path: Path, monkeypatch):
    server = tmp_path / "bin" / "llama-server"
    server.parent.mkdir()
    server.write_bytes(b"synthetic")
    (tmp_path / setup.MODEL.name).write_bytes(b"model")
    monkeypatch.setattr(setup, "MODEL", dataclasses.replace(setup.MODEL, size=5))
    manifest = {
        "llama": setup.LLAMA_COMMIT, "server_sha256": setup._digest(server),
        "model": {"sha256": setup.MODEL.sha256},
    }  # fmt: skip

    def record(**changes: object) -> None:
        (tmp_path / setup.MANIFEST).write_text(json.dumps({**manifest, **changes}))

    record()
    assert setup.installed(tmp_path).server == server
    for wrong in ({"llama": "0" * 40}, {"server_sha256": "0" * 64}, {"model": {"sha256": ""}}):
        record(**wrong)
        with pytest.raises(setup.SetupError):
            setup.installed(tmp_path)

    # Installing again rebuilds it instead of recording it under the new version.
    built = tmp_path / "built"
    built.write_bytes(b"rebuilt")
    (tmp_path / "build" / "source").mkdir(parents=True)
    (tmp_path / "build" / "source" / "LICENSE").write_text("synthetic")
    monkeypatch.setattr(setup, "_fetch", lambda item, directory: directory / item.name)
    monkeypatch.setattr(setup, "_build", lambda *_: built)
    (tmp_path / setup.LICENCE.name).write_text("synthetic")
    record(llama="0" * 40)
    setup.install(tmp_path, 1)
    assert setup.installed(tmp_path).server.read_bytes() == b"rebuilt"


def test_the_model_server_needs_a_complete_installation(tmp_path: Path):
    done = subprocess.run(
        [sys.executable, "-m", "hearth.ember.inference_cli", "serve",
         "--model-dir", str(tmp_path), "--socket", str(tmp_path / "s" / "i.sock")],
        env={"PYTHONPATH": SRC}, capture_output=True, text=True,
    )  # fmt: skip
    assert done.returncode == 1 and "run hearth-ember setup" in done.stderr
    assert not (tmp_path / "s").exists()


def test_the_model_server_is_started_without_network_disk_or_prompt_log(tmp_path: Path):
    found = setup.Installed(tmp_path / "server", tmp_path / "model")
    line = inference_cli.command(found, tmp_path / "i.sock", 4)
    assert line[line.index("--host") + 1].endswith(".sock")
    assert {"--offline", "--no-slots", "--no-ui"} <= set(line)
    assert line[line.index("--cache-ram") + 1] == "0"
    assert line[line.index("--parallel") + 1] == "1"
    assert not {"--slot-save-path", "--log-prompts-dir", "--log-file", "--port"} & set(line)
