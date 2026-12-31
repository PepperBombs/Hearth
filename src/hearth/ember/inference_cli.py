"""Runs the pinned llama-server on a Unix socket, for one other user at most.

It keeps no prompt on disk, writes no request content to its log and gets no
network address. The model files must have been installed by ``hearth-ember setup``.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import resource
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import MODEL_NAME, setup, sockets
from .inference import Inference

CONTEXT_TOKENS = 16_384
START_SECONDS = 180
STOP_SECONDS = 10
PR_SET_PDEATHSIG = 1


def command(installed: setup.Installed, socket: Path, threads: int) -> list[str]:
    return [
        str(installed.server), "--model", str(installed.model), "--alias", MODEL_NAME,
        "--host", str(socket),  # a path that ends in .sock is a Unix socket
        "--load-mode", "none",  # mapped weights would be held twice once repacked for the CPU
        "--ctx-size", str(CONTEXT_TOKENS), "--threads", str(threads),
        "--parallel", "1",  # one slot, so its cache can be replaced as a whole
        "--cache-ram", "0", "--no-cache-idle-slots",  # no second copy of old prompts
        "--no-slots", "--no-ui", "--offline", "--reasoning", "off",
        "--log-verbosity", "1",  # errors only; no request content
    ]  # fmt: skip


def _serve(args: argparse.Namespace) -> int:
    installed = setup.installed(args.model_dir)
    if args.socket.suffix != ".sock":
        raise sockets.SocketRefusal("the socket path must end in .sock")
    mask = sockets.prepare(args.socket, args.shared)
    # A crash must not write prompts to a core file.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    stopping: list[int] = []
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda received, _: stopping.append(received))
    libc = ctypes.CDLL(None, use_errno=True)
    server = subprocess.Popen(
        command(installed, args.socket, args.threads),
        # LLAMA_* variables could add options, such as a log of all prompts.
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        umask=mask,
        preexec_fn=lambda: libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL),
    )  # fmt: skip
    ready = False

    def relay() -> None:
        """Pass on start-up errors only. Later ones could quote a prompt or an answer."""
        assert server.stderr is not None
        for line in server.stderr:
            if not ready:
                sys.stderr.buffer.write(line)
                sys.stderr.buffer.flush()

    threading.Thread(target=relay, daemon=True).start()
    try:
        client = Inference(args.socket)
        deadline = time.monotonic() + START_SECONDS
        while not stopping and server.poll() is None:
            if not ready:
                ready = client.state() == "ok"
                if ready:
                    print("hearth-inference: ready", file=sys.stderr, flush=True)
                elif time.monotonic() > deadline:
                    print("hearth-inference: the model did not load in time", file=sys.stderr)
                    return 1
            time.sleep(0.2)
        if not stopping:
            print(f"hearth-inference: llama-server ended with {server.poll()}", file=sys.stderr)
            return 1
        return 0
    finally:
        server.terminate()
        try:
            server.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        args.socket.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hearth-inference", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the model server in the foreground")
    serve.add_argument("--model-dir", type=Path, required=True)
    serve.add_argument("--socket", type=Path, required=True)
    serve.add_argument(
        "--shared", action="store_true",
        help="the prepared directory (2750 or 2710) lets its group connect",
    )  # fmt: skip
    serve.add_argument("--threads", type=int, default=os.cpu_count() or 4)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        return _serve(args)
    except (setup.SetupError, sockets.SocketRefusal) as error:
        print(f"hearth-inference: {error}", file=sys.stderr)
    except OSError as error:
        print(f"hearth-inference: {type(error).__name__}: {error.strerror}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
