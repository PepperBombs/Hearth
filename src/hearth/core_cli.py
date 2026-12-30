"""The core command: ``serve`` runs the core, the others need it stopped.

All of them take the same lock, so a database never has two users.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from . import runtime
from .credentials import CredentialFileError, reserve_credential, write_credential
from .errors import StorageError
from .owner_service import initialize
from .protocol import Channel
from .runtime import ChannelAccess, RuntimeRefusal
from .server import CoreServer, leave
from .storage import Database


def _init(args: argparse.Namespace) -> int:
    """Create the database and the owner. The credential only goes to the new file."""
    args.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = _locked(args)
    reserve_credential(args.credential_out)
    try:
        write_credential(args.credential_out, initialize(database))
    except BaseException:
        args.credential_out.unlink(missing_ok=True)
        raise
    print(json.dumps({"credential_file": str(args.credential_out)}, ensure_ascii=False))
    return 0


def _migrate(args: argparse.Namespace) -> int:
    print(json.dumps({"applied": _locked(args).migrate()}))
    return 0


def _serve(args: argparse.Namespace) -> int:
    access: dict[Channel, ChannelAccess] = {
        "agent": _access(args.agent_uid, args.agent_gid),
        "owner": _access(args.owner_uid, args.owner_gid),
    }
    separated = args.mode == "separated"
    _check_mode(separated, args.agent_uid, access)
    database = _locked(args)
    runtime.prepare_runtime(args.runtime_dir, args.data_dir, access, args.unmapped_ancestor)
    # Two cores with different data must not share sockets either.
    runtime.acquire_lock(args.runtime_dir)
    database.migrate()
    return leave(CoreServer(database.path, args.runtime_dir, access, separated=separated).run())


def _locked(args: argparse.Namespace) -> Database:
    runtime.check_data_directory(args.data_dir, args.unmapped_ancestor)
    runtime.acquire_lock(args.data_dir)
    return Database(args.data_dir / runtime.DATABASE_NAME)


def _check_mode(
    separated: bool, agent_uids: list[int] | None, access: dict[Channel, ChannelAccess]
) -> None:
    """Never let another user in under the rules meant for a single one."""
    if not separated:
        if any(channel.uids != {os.geteuid()} for channel in access.values()):
            raise RuntimeRefusal("other uids than the core's own need --mode separated")
        return
    if not agent_uids:
        raise RuntimeRefusal("--mode separated needs the --agent-uid of every agent")
    if access["agent"].uids & {os.geteuid(), *access["owner"].uids}:
        raise RuntimeRefusal("in separated mode no agent may share the uid of the core or owner")


def _access(uids: list[int] | None, gid: int | None) -> ChannelAccess:
    if gid is not None and not uids:
        raise RuntimeRefusal("a socket group needs the allowed uids of that channel as well")
    return ChannelAccess(frozenset(uids or [os.geteuid()]), gid)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hearth-core", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    sub = commands.add_parser("serve", help="run the core in the foreground")
    sub.set_defaults(run=_serve)
    sub.add_argument("--data-dir", type=_absolute, required=True)
    sub.add_argument("--runtime-dir", type=_absolute, required=True)
    sub.add_argument(
        "--mode",
        choices=("single-user", "separated"),
        required=True,
        help="separated: each agent connects only from the uid the owner registered for it;"
        " single-user: everything runs as one user and agents are not isolated",
    )
    for channel in ("agent", "owner"):
        sub.add_argument(
            f"--{channel}-uid",
            type=int,
            action="append",
            help=f"uid allowed on the {channel} socket; repeatable; default: the core's own",
        )
        sub.add_argument(
            f"--{channel}-gid",
            type=int,
            help=f"group of the prepared {channel} directory; makes the socket 0660",
        )

    sub = commands.add_parser("init", help="create the database and the owner credential")
    sub.set_defaults(run=_init)
    sub.add_argument("--data-dir", type=_absolute, required=True)
    sub.add_argument("--credential-out", type=Path, required=True)

    sub = commands.add_parser("migrate", help="apply pending migrations while the core is stopped")
    sub.set_defaults(run=_migrate)
    sub.add_argument("--data-dir", type=_absolute, required=True)
    for sub in commands.choices.values():
        sub.add_argument(
            "--unmapped-ancestor",
            type=_absolute,
            action="append",
            default=[],
            help="directory above the core's that was checked, outside this user namespace,"
            " to belong to the host's root; repeatable",
        )
    return parser


def _absolute(value: str) -> Path:
    return Path(value).absolute()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    os.umask(0o077)
    try:
        status: int = args.run(args)
        return status
    except (RuntimeRefusal, StorageError, CredentialFileError) as error:
        print(f"hearth-core: {error}", file=sys.stderr)
    except (OSError, sqlite3.Error) as error:
        print(f"hearth-core: {type(error).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
