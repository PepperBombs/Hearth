"""The owner's command. It needs the owner credential, which no agent is given."""

from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from . import integration, model
from .contracts import BundleError
from .core import Content
from .credentials import (
    CredentialFileError,
    read_credential,
    reserve_credential,
    write_credential,
)
from .errors import HearthError, StorageError
from .owner_service import ApprovalPreview, OwnerService, initialize
from .storage import Database

APPROVAL_WORD = "approve"
Command = Callable[[OwnerService, argparse.Namespace], object]


def printable(value: object) -> str:
    """JSON with every control and format character escaped.

    Agent-written text appears on the approval screen. Terminal escapes or
    bidirectional overrides in it must not be able to fake what is approved.
    """
    output = json.dumps(value, ensure_ascii=False, indent=2)
    return "".join(
        char
        if char == "\n" or unicodedata.category(char) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
        else "".join(f"\\u{int.from_bytes(pair, 'big'):04x}" for pair in _utf16_units(char))
        for char in output
    )


def _utf16_units(char: str) -> list[bytes]:
    raw = char.encode("utf-16-be", "surrogatepass")
    return [raw[index : index + 2] for index in range(0, len(raw), 2)]


def _show(value: object) -> None:
    print(printable(value))


def _show_preview(preview: ApprovalPreview) -> None:
    proposal = preview.proposal
    _show(
        {
            "approve": {
                "agent": {"id": proposal.agent_id, "name": preview.agent_name},
                "action": proposal.action,
                "recipient": proposal.recipient,
                "recipient_chain": preview.recipient_chain,
                "purpose": proposal.purpose,
                "purpose_note": "declared by the agent; Hearth cannot prove how data is used",
                "scope": preview.scope,
                "memory_id": proposal.memory_id,
                "version": proposal.version,
                "current_version": preview.current_version,
                "not_before": proposal.not_before,
                "expires_at": proposal.expires_at,
                "fields": list(proposal.fields),
                "content": preview.content,
            }
        }
    )


def _approve(owner: OwnerService, args: argparse.Namespace) -> None:
    if args.request:
        proposal = owner.proposal_from_request(args.request)
    else:
        needed = (args.agent, args.memory, args.version, args.field, args.purpose, args.expires_in)
        if any(item is None for item in needed):
            raise HearthError("invalid_request")
        proposal = owner.propose(
            agent_id=args.agent,
            memory_id=args.memory,
            version=args.version,
            fields=args.field,
            purpose=args.purpose,
            action=args.action,
            recipient=args.recipient,
            duration_seconds=args.expires_in,
        )
    preview = owner.preview_grant(proposal)
    _show_preview(preview)
    print(f"Type '{APPROVAL_WORD}' to approve exactly this: ", end="", file=sys.stderr, flush=True)
    sys.stdout.flush()
    if sys.stdin.readline().strip() != APPROVAL_WORD:
        raise SystemExit("Not approved. No grant was created.")
    _show({"grant_id": owner.approve_grant(preview)})


def _body(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).read_text("utf-8")


def _content(args: argparse.Namespace) -> Content:
    return {
        "kind": args.kind,
        "title": args.title,
        "body": _body(args.body_file),
        "evidence": args.evidence,
        "occurred_at": args.occurred_at,
    }


def _mark(status: str) -> Command:
    return lambda owner, args: owner.set_assertion(args.memory, args.version, status)


def _issue_to_file(path: Path, issue: Callable[[], tuple[dict[str, str], str]]) -> dict[str, str]:
    """``issue`` returns (public result, token); the token only goes to the file."""
    reserve_credential(path)
    try:
        result, token = issue()
        write_credential(path, token)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {**result, "credential_file": str(path)}


def _register(owner: OwnerService, args: argparse.Namespace) -> None:
    def issue() -> tuple[dict[str, str], str]:
        created = owner.register_agent(
            name=args.name, model_provider=args.provider, write_scopes=args.write_scope
        )
        return {"agent_id": created["agent_id"]}, created["token"]

    _show(_issue_to_file(args.credential_out, issue))


def _rotate(owner: OwnerService, args: argparse.Namespace) -> None:
    _show(
        _issue_to_file(
            args.credential_out,
            lambda: ({"agent_id": args.agent}, owner.rotate_agent_credential(args.agent)),
        )
    )


def _init(args: argparse.Namespace) -> None:
    _show(
        _issue_to_file(
            args.credential_out, lambda: ({"database": str(args.db)}, initialize(Database(args.db)))
        )
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hearth-owner", description=__doc__)
    parser.add_argument("--db", type=Path, default=os.environ.get("HEARTH_DB"))
    parser.add_argument(
        "--credential-file",
        type=Path,
        default=os.environ.get("HEARTH_OWNER_CREDENTIAL_FILE"),
        help="private file holding the owner credential",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def command(
        name: str, run: Command | None, *positional: str, help: str
    ) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help)
        for item in positional:
            sub.add_argument(item)
        sub.set_defaults(run=run)
        return sub

    def content(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--kind", choices=model.KINDS, required=True)
        sub.add_argument("--title", required=True)
        sub.add_argument("--body-file", required=True, help="UTF-8 file, or - for stdin")
        sub.add_argument("--evidence")
        sub.add_argument("--occurred-at")

    sub = command("init", None, help="create the database and the owner credential")
    sub.add_argument("--credential-out", type=Path, required=True)

    sub = command("agent-add", _register, help="register an agent identity")
    sub.add_argument("--name", required=True)
    sub.add_argument(
        "--provider",
        required=True,
        help="model provider behind the agent: none, unknown or provider:<name>",
    )
    sub.add_argument("--write-scope", action="append", default=[])
    sub.add_argument("--credential-out", type=Path, required=True)
    sub = command("agent-rotate", _rotate, "agent", help="replace an agent credential")
    sub.add_argument("--credential-out", type=Path, required=True)
    command("agent-disable", lambda o, a: o.disable_agent(a.agent), "agent", help="disable")
    command(
        "agent-provider",
        lambda o, a: o.set_model_provider(a.agent, a.provider),
        "agent",
        "provider",
        help="change the model provider behind an agent",
    )
    command("agents", lambda o, a: _show(o.list_agents()), help="list agents")
    command("purpose-add", lambda o, a: o.add_purpose(a.purpose), "purpose", help="register")
    command("provider-add", lambda o, a: o.add_provider(a.provider), "provider", help="register")

    sub = command(
        "memory-add",
        lambda o, a: _show(o.add_memory(scope=a.scope, **_content(a))),
        help="record your own statement",
    )
    sub.add_argument("--scope", required=True)
    content(sub)
    sub = command(
        "memory-update",
        lambda o, a: _show(
            o.update_memory(memory_id=a.memory, expected_version=a.expected_version, **_content(a))
        ),
        "memory",
        help="add a version",
    )
    sub.add_argument("--expected-version", type=int, required=True)
    content(sub)
    sub = command(
        "memory-get", lambda o, a: _show(o.get_memory(a.memory, a.version)), "memory", help="show"
    )
    sub.add_argument("--version", type=int)
    command(
        "memory-history", lambda o, a: _show(o.history(a.memory)), "memory", help="all versions"
    )
    sub = command("memory-search", lambda o, a: _show(o.search_memories(a.query)), help="search")
    sub.add_argument("--query")
    for name, status in (("memory-confirm", "user_confirmed"), ("memory-dispute", "disputed")):
        sub = command(
            name,
            _mark(status),
            "memory",
            help=f"mark one version {status}; shares nothing",
        )
        sub.add_argument("--version", type=int, required=True)
    command("memory-delete", lambda o, a: o.delete_memory(a.memory), "memory", help="delete")

    command("requests", lambda o, a: _show(o.list_access_requests()), help="pending requests")
    command("request-deny", lambda o, a: o.deny_access_request(a.request), "request", help="refuse")
    sub = command("grant-approve", _approve, help="preview, then approve one grant")
    sub.add_argument("--request", help="approve a pending access request")
    sub.add_argument("--agent")
    sub.add_argument("--memory")
    sub.add_argument("--version", type=int)
    sub.add_argument("--field", action="append", choices=model.FIELDS)
    sub.add_argument("--purpose")
    sub.add_argument("--action", choices=model.ACTIONS, default="read")
    sub.add_argument("--recipient")
    sub.add_argument("--expires-in", type=int, metavar="SECONDS")
    command("grants", lambda o, a: _show(o.list_grants()), help="list grants")
    command("grant-revoke", lambda o, a: o.revoke_grant(a.grant), "grant", help="revoke")
    sub = command(
        "audit", lambda o, a: _show(o.read_audit(after=a.after, limit=a.limit)), help="audit log"
    )
    sub.add_argument("--after", type=int, default=0)
    sub.add_argument("--limit", type=int, default=1000)

    sub = command(
        "source-authorize",
        lambda o, a: o.authorize_source_root(
            root_label=a.label, path=str(a.path.resolve(strict=True)), scope=a.scope, kind=a.kind
        ),
        "label",
        help="allow one folder to be scanned",
    )
    sub.add_argument("path", type=Path)
    sub.add_argument("--scope", required=True)
    sub.add_argument("--kind", choices=model.KINDS, default="project_context")
    command("source-revoke", lambda o, a: o.revoke_source_root(a.label), "label", help="stop scans")
    command(
        "import-markdown",
        lambda o, a: _show(asdict(integration.import_markdown(o, a.label))),
        "label",
        help="scan an authorised folder",
    )
    sub = command(
        "export",
        lambda o, a: integration.export_bundle(o, a.destination),
        help="write a bundle",
    )
    sub.add_argument("destination", type=Path)
    sub = command(
        "import",
        lambda o, a: _show(asdict(integration.import_bundle(o, a.source))),
        help="merge a bundle",
    )
    sub.add_argument("source", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.db is None:
        parser.error("--db or HEARTH_DB is required")
    try:
        if args.command == "init":
            _init(args)
            return 0
        if args.credential_file is None:
            parser.error("--credential-file or HEARTH_OWNER_CREDENTIAL_FILE is required")
        args.run(OwnerService(Database(args.db), read_credential(args.credential_file)), args)
        return 0
    except HearthError as error:
        print(printable(error.as_dict()), file=sys.stderr)
    except BundleError as error:
        print(f"hearth-owner: {error.code}", file=sys.stderr)
    except (CredentialFileError, StorageError, integration.AdapterNotImplementedError) as error:
        print(f"hearth-owner: {error}", file=sys.stderr)
    except (OSError, UnicodeError) as error:
        print(f"hearth-owner: {type(error).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
