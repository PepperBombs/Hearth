"""Ember's commands: ``setup`` once with network access, then ``serve`` and ``health``."""

from __future__ import annotations

import argparse
import json
import os
import resource
import signal
import socket
import sqlite3
import sys
from pathlib import Path

from ..client import CoreClient
from ..credentials import CredentialFileError, read_credential
from ..errors import HearthError
from . import setup, sockets
from .agent import Ember
from .client import EmberClient
from .inference import Inference
from .memory import MemoryReader
from .server import EmberServer
from .store import Store, StoreError


def _setup(args: argparse.Namespace) -> int:
    setup.install(args.model_dir.absolute(), args.jobs)
    print(f"hearth-ember: installed in {args.model_dir}", file=sys.stderr)
    return 0


def _serve(args: argparse.Namespace) -> int:
    for name, variable in (("core_socket", "HEARTH_AGENT_SOCKET"),
                           ("credential_file", "HEARTH_AGENT_CREDENTIAL_FILE")):  # fmt: skip
        if getattr(args, name) is None:
            raise ValueError(f"--{name.replace('_', '-')} or {variable} is needed")
    # A crash must not write what was read to a core file.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    core = CoreClient(
        args.core_socket, "agent", read_credential(args.credential_file), args.core_uid
    )
    store = Store(args.state_dir)
    ember = Ember(store, MemoryReader(core), Inference(args.inference_socket, args.inference_uid))
    mask = sockets.prepare(args.socket, args.shared)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.umask(mask)
    try:
        listener.bind(str(args.socket))
    finally:
        os.umask(previous)
    listener.listen(16)
    gateway = os.geteuid() if args.gateway_uid is None else args.gateway_uid
    server = EmberServer(ember, listener, gateway)
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: server.stop())
    try:
        clean = server.run(
            lambda: print("hearth-ember: ready", file=sys.stderr, flush=True)
        )
    finally:
        args.socket.unlink(missing_ok=True)
    if not clean:
        os._exit(1)  # SQLite rolls back whatever was not committed
    store.close()
    return 0


def _health(args: argparse.Namespace) -> int:
    found = EmberClient(args.socket, args.ember_uid).call("health")
    print(json.dumps(found, ensure_ascii=False))
    return 0 if found["status"] == "ok" else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hearth-ember", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    sub = commands.add_parser("setup", help="download, check and build the model and its runtime")
    sub.set_defaults(run=_setup)
    sub.add_argument("--model-dir", type=Path, required=True)
    sub.add_argument("--jobs", type=int, default=os.cpu_count() or 4)

    sub = commands.add_parser("serve", help="run Ember in the foreground; stop with SIGTERM")
    sub.set_defaults(run=_serve)
    environment = os.environ
    core_uid = environment.get("HEARTH_CORE_UID", "")
    sub.add_argument("--socket", type=Path, required=True)
    sub.add_argument(
        "--shared", action="store_true",
        help="the prepared directory (2750 or 2710) lets its group connect",
    )  # fmt: skip
    sub.add_argument("--gateway-uid", type=int, help="the only user served; default: its own")
    sub.add_argument("--core-socket", type=Path, default=environment.get("HEARTH_AGENT_SOCKET"))
    sub.add_argument("--core-uid", type=int, default=core_uid or None)
    sub.add_argument(
        "--credential-file", type=Path, default=environment.get("HEARTH_AGENT_CREDENTIAL_FILE")
    )
    sub.add_argument("--inference-socket", type=Path, required=True)
    sub.add_argument("--inference-uid", type=int, help="user of the model server; default: its own")
    sub.add_argument("--state-dir", type=Path, required=True, help="private directory (0700)")

    sub = commands.add_parser("health", help="ask a running Ember, as the gateway's user")
    sub.set_defaults(run=_health)
    sub.add_argument("--socket", type=Path, required=True)
    sub.add_argument("--ember-uid", type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command != "setup":
        os.umask(0o077)
    try:
        status: int = args.run(args)
        return status
    except HearthError as error:
        print(f"hearth-ember: {error.code}", file=sys.stderr)
    except (
        setup.SetupError, sockets.SocketRefusal, StoreError, CredentialFileError, ValueError,
    ) as error:  # fmt: skip
        print(f"hearth-ember: {error}", file=sys.stderr)
    except (OSError, sqlite3.Error) as error:
        print(f"hearth-ember: {type(error).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
