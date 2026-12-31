"""``hearth-web``: the local web entry for the owner.

``serve`` runs it in the foreground. ``login-code`` prints a new single-use code,
which the owner types into the page. Both must run as the owner's user.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import socket
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn

from ..client import configured_core_uid
from ..credentials import CredentialFileError, read_credential
from .app import Gateway
from .ember import Ember, configured_uid
from .login import Sessions, discard_code, issue_code, private_directory
from .owner import Core, Owner
from .static import load

ADDRESS = "127.0.0.1"
PORT = 8790


class _Server(uvicorn.Server):
    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        """Stop on SIGTERM and SIGINT, and then exit normally instead of by the signal."""
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, self.handle_exit)
        yield


def listen(address: str, port: int) -> socket.socket:
    if address != ADDRESS:
        raise OSError(f"only {ADDRESS} is allowed; forward the port to view from elsewhere")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((ADDRESS, port))
        listener.listen(128)
        listener.setblocking(False)
    except OSError:
        listener.close()
        raise
    return listener


async def _run(server: _Server, listener: socket.socket) -> None:
    async def announce() -> None:
        while not server.started:
            await asyncio.sleep(0.01)
        print("hearth-web: ready", file=sys.stderr, flush=True)

    ready = asyncio.ensure_future(announce())
    await server.serve(sockets=[listener])
    ready.cancel()


def _serve(args: argparse.Namespace) -> int:
    private_directory(args.state_dir)
    discard_code(args.state_dir)
    listener = listen(args.address, args.port)
    port: int = listener.getsockname()[1]
    core = Core(args.owner_socket, read_credential(args.credential_file), args.core_uid)
    owner = Owner(core)
    ember = Ember(
        args.ember_socket, configured_uid(args.ember_uid), owner.scope_of, args.model_missing
    )
    gateway = Gateway(owner, ember, Sessions(args.state_dir), load(args.web_dir), port)
    # Its log could name paths and queries. Ours says only what kind of failure it was.
    logging.getLogger("uvicorn").disabled = True
    config = uvicorn.Config(
        gateway, log_config=None, access_log=False, lifespan="off", ws="none", http="h11",
        loop="asyncio", proxy_headers=False, server_header=False, limit_concurrency=100,
        timeout_keep_alive=5, timeout_graceful_shutdown=3, h11_max_incomplete_event_size=16384,
    )  # fmt: skip
    asyncio.run(_run(_Server(config), listener))
    core.close()
    sys.stderr.flush()
    os._exit(0)  # a request still waiting for the core or Ember must not hold us up


def _login_code(args: argparse.Namespace) -> int:
    print(issue_code(args.state_dir))
    return 0


def _path(value: str) -> Path:
    return Path(value).absolute()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hearth-web", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the web entry in the foreground")
    serve.set_defaults(run=_serve)
    serve.add_argument("--address", default=ADDRESS, help=f"must be {ADDRESS}")
    serve.add_argument("--port", type=int, default=PORT)
    serve.add_argument("--web-dir", type=_path, required=True, help="the front end's files")
    serve.add_argument("--ember-socket", type=_path, required=True)
    serve.add_argument("--ember-uid", type=int, help="uid Ember must have; default: this one")
    serve.add_argument(
        "--model-missing", action="store_true", help="say that no model is installed"
    )
    for name, variable in (
        ("--owner-socket", "HEARTH_OWNER_SOCKET"),
        ("--credential-file", "HEARTH_OWNER_CREDENTIAL_FILE"),
    ):
        value = os.environ.get(variable)
        serve.add_argument(
            name, type=_path, default=value, required=value is None, help=f"or {variable}"
        )
    login = commands.add_parser("login-code", help="print a new single-use sign-in code")
    login.set_defaults(run=_login_code)
    for sub in (serve, login):
        sub.add_argument("--state-dir", type=_path, required=True, help="private, mode 0700")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    os.umask(0o077)
    try:
        args.core_uid = configured_core_uid()
        status: int = args.run(args)
        return status
    except (CredentialFileError, OSError, ValueError) as error:
        print(f"hearth-web: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
