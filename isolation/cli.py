"""Command line interface for the Hearth 1.5 unprivileged isolation environment."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from . import environment as env
from . import real_core


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hearth-isolation",
        description=(
            "Unprivileged Hearth 1.5 synthetic verification environment. "
            "Creates layouts outside the repository; no root, no TCP listeners."
        ),
    )
    commands = parser.add_subparsers(dest="subcommand", required=True)

    commands.add_parser("preflight", help="report host facts for unprivileged isolation")

    prepare = commands.add_parser("prepare", help="create a runtime layout")
    prepare.add_argument(
        "--mode",
        choices=(env.SINGLE_USER_MODE, env.USERNS_MODE, "userns"),
        required=True,
    )
    prepare.add_argument("--root", required=True, help="new runtime directory outside the repo")

    verify = commands.add_parser(
        "verify-separation",
        help="run real OS permission checks in separate role identities",
    )
    verify.add_argument(
        "--mode",
        choices=("auto", env.SINGLE_USER_MODE, env.USERNS_MODE, "userns"),
        default="auto",
    )
    verify.add_argument(
        "--root",
        help=(
            "new root for userns verification (removed unless --keep); "
            "existing root for single-user"
        ),
    )
    verify.add_argument("--keep", action="store_true", help="keep the verified layout on disk")

    destroy = commands.add_parser("destroy", help="remove a layout created by this tool")
    destroy.add_argument("--root", required=True)

    show_env = commands.add_parser(
        "show-env", help="print environment variables for one role (JSON, no secrets)"
    )
    show_env.add_argument("--root", required=True)
    show_env.add_argument(
        "--role",
        choices=env.ROLE_CHOICES,
        required=True,
        help="one identity of the layout (agent aliases agent-a)",
    )
    show_env.add_argument("--agent-name", default=None)

    bootstrap = commands.add_parser(
        "bootstrap",
        help="install Hearth in a separated layout and create its database and owner",
    )
    bootstrap.add_argument("--root", required=True)

    serve = commands.add_parser("serve", help="run the real core of a bootstrapped layout")
    serve.add_argument("--root", required=True)
    serve.add_argument("--ready-timeout", type=float, default=20.0)

    hand_over = commands.add_parser(
        "hand-over", help="move a credential file from the owner's directory to one agent"
    )
    hand_over.add_argument("--root", required=True)
    hand_over.add_argument("--name", required=True, help="file name in the owner's directory")
    hand_over.add_argument("--agent", required=True)

    run_role = commands.add_parser(
        "run-role",
        help="run a command as one identity in the layout's isolation mode",
    )
    run_role.add_argument("--root", required=True)
    run_role.add_argument(
        "--role",
        choices=env.ROLE_CHOICES,
        required=True,
        help="one identity of the layout (agent aliases agent-a)",
    )
    run_role.add_argument("--agent-name", default=None)
    for sub in (serve, run_role):
        sub.add_argument(
            "--parent", type=int, metavar="PID", help="end when this parent process does"
        )
    run_role.add_argument("command", nargs=argparse.REMAINDER)
    return parser


def _normalise_mode(mode: str) -> str:
    return env.USERNS_MODE if mode == "userns" else mode


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if getattr(args, "parent", None) is not None:
            env.end_with_parent(args.parent)
        if args.subcommand == "preflight":
            _print_json(env.preflight())
            return 0
        if args.subcommand == "prepare":
            mode = _normalise_mode(args.mode)
            if mode == env.SINGLE_USER_MODE:
                _print_json(env.prepare_single_user(args.root))
            else:
                _print_json(env.prepare_userns(args.root))
            return 0
        if args.subcommand == "verify-separation":
            mode = _normalise_mode(args.mode)
            if mode == env.SINGLE_USER_MODE:
                if not args.root:
                    parser.error("--root is required for single-user verification")
                result = env.verify_separation_single_user(args.root)
            else:
                result = env.verify_separation(args.root, keep=args.keep)
            _print_json(result)
            if result.get("status") == "verified":
                return 0
            if result.get("status") == "unverified":
                return 2
            return 1
        if args.subcommand == "destroy":
            _print_json(env.destroy(args.root))
            return 0
        if args.subcommand == "show-env":
            _print_json(env.show_env(args.root, args.role, agent_name=args.agent_name))
            return 0
        if args.subcommand == "bootstrap":
            _print_json(real_core.bootstrap(args.root))
            return 0
        if args.subcommand == "serve":
            return real_core.serve(args.root, args.ready_timeout)
        if args.subcommand == "hand-over":
            _print_json(real_core.hand_over(args.root, args.name, args.agent))
            return 0
        if args.subcommand == "run-role":
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            if not command:
                parser.error("run-role requires a command after --")
            return env.run_role(
                args.root,
                args.role,
                command,
                agent_name=args.agent_name,
            )
        parser.error(f"unknown command: {args.subcommand}")
    except env.PrerequisiteError as exc:
        print(f"hearth-isolation: unverified: {exc}", file=sys.stderr)
        return 2
    except env.IsolationError as exc:
        print(f"hearth-isolation: {exc}", file=sys.stderr)
        return 1
    return 1
