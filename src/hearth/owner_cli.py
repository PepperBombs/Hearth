"""The owner's command: a thin client of the core's owner socket.

It needs the owner credential, which no agent is given. It opens the files the
owner names and passes them to the core as descriptors, never as paths.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import model
from .adapters import markdown, portable
from .client import CoreClient, configured_core_uid
from .contracts import BundleError
from .credentials import (
    CredentialFileError,
    read_credential,
    reserve_credential,
    write_credential,
)
from .errors import HearthError

APPROVAL_WORD = "approve"
AUDIT_PAGE = 1000
Command = Callable[[CoreClient, argparse.Namespace], object]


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


def _status(core: CoreClient, args: argparse.Namespace) -> None:
    _show(core.call("core_status", {}))


def _run(method: str, **names: str) -> Command:
    """A command without output. ``names`` maps parameters to argument names."""
    return lambda core, args: core.call(
        method, {parameter: getattr(args, name) for parameter, name in names.items()}
    )


def _list(core: CoreClient, method: str, **params: Any) -> list[dict[str, Any]]:
    """All pages. Each page is a transaction of its own."""
    page = core.call(method, params)
    rows = list(page["items"])
    while page["next"] is not None:
        page = core.call(method, {**params, "cursor": page["next"]})
        rows += page["items"]
    return rows


def _audit(core: CoreClient, args: argparse.Namespace) -> None:
    rows: list[dict[str, Any]] = []
    after: int | None = args.after
    while after is not None and len(rows) < args.limit:
        limit = min(args.limit - len(rows), AUDIT_PAGE)
        page = core.call("audit_read", {"after": after, "limit": limit})
        rows += page["items"]
        after = page["next"][0] if page["next"] else None
    _show(rows)


def _show_preview(preview: dict[str, Any]) -> None:
    proposal = preview["proposal"]
    _show(
        {
            "approve": {
                "agent": {"id": proposal["agent_id"], "name": preview["agent_name"]},
                "action": proposal["action"],
                "recipient": proposal["recipient"],
                "recipient_chain": preview["recipient_chain"],
                "purpose": proposal["purpose"],
                "purpose_note": "declared by the agent; Hearth cannot prove how data is used",
                "scope": preview["scope"],
                "memory_id": proposal["memory_id"],
                "version": proposal["version"],
                "current_version": preview["current_version"],
                "not_before": proposal["not_before"],
                "expires_at": proposal["expires_at"],
                "fields": proposal["fields"],
                "content": preview["content"],
            }
        }
    )


def _approve(core: CoreClient, args: argparse.Namespace) -> None:
    if args.request:
        preview = core.call("request_preview", {"access_request_id": args.request})
    else:
        needed = (args.agent, args.memory, args.version, args.field, args.purpose, args.expires_in)
        if any(item is None for item in needed):
            raise HearthError("invalid_request")
        terms = {
            "agent_id": args.agent,
            "memory_id": args.memory,
            "version": args.version,
            "fields": args.field,
            "purpose": args.purpose,
            "action": args.action,
            "recipient": args.recipient,
            "duration_seconds": args.expires_in,
        }
        preview = core.call("grant_preview", _given(terms))
    _show_preview(preview)
    print(f"Type '{APPROVAL_WORD}' to approve exactly this: ", end="", file=sys.stderr, flush=True)
    sys.stdout.flush()
    if sys.stdin.readline().strip() != APPROVAL_WORD:
        raise SystemExit("Not approved. No grant was created.")
    # The core creates the grant only if the digest still matches what was shown.
    _show(
        core.call("grant_approve", {"proposal": preview["proposal"], "digest": preview["digest"]})
    )


def _given(params: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in params.items() if value is not None}


def _body(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).read_text("utf-8")


def _content(args: argparse.Namespace) -> dict[str, Any]:
    content = {
        "kind": args.kind,
        "title": args.title,
        "body": _body(args.body_file),
        "evidence": args.evidence,
        "occurred_at": args.occurred_at,
    }
    return _given(content)


def _mark(status: str) -> Command:
    return lambda core, args: core.call(
        "memory_assert", {"memory_id": args.memory, "version": args.version, "status": status}
    )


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


def _register(core: CoreClient, args: argparse.Namespace) -> None:
    def issue() -> tuple[dict[str, str], str]:
        created = core.call(
            "agent_add",
            _given(
                {
                    "name": args.name,
                    "model_provider": args.provider,
                    "write_scopes": args.write_scope,
                    "uid": args.uid,
                }
            ),
        )
        return {"agent_id": created["agent_id"]}, created["token"]

    _show(_issue_to_file(args.credential_out, issue))


def _rotate(core: CoreClient, args: argparse.Namespace) -> None:
    def issue() -> tuple[dict[str, str], str]:
        return {"agent_id": args.agent}, core.call("agent_rotate", {"agent_id": args.agent})[
            "token"
        ]

    _show(_issue_to_file(args.credential_out, issue))


def _authorize_source(core: CoreClient, args: argparse.Namespace) -> None:
    path = str(args.path.resolve(strict=True))
    core.call(
        "source_authorize",
        {"root_label": args.label, "path": path, "scope": args.scope, "kind": args.kind},
    )


def _import_markdown(core: CoreClient, args: argparse.Namespace) -> None:
    path = core.call("source_path", {"root_label": args.label})["path"]
    try:
        root = markdown.open_root(Path(path))  # refuses a link at every level
    except OSError:
        raise HearthError("forbidden") from None
    try:
        _show(core.call("markdown_import", {"root_label": args.label}, descriptor=root))
    finally:
        os.close(root)


def _export(core: CoreClient, args: argparse.Namespace) -> None:
    with portable.staged_bundle(args.destination) as file:
        core.call("bundle_export", {}, descriptor=file)


def _import_bundle(core: CoreClient, args: argparse.Namespace) -> None:
    file = portable.open_bundle(args.source)
    try:
        _show(core.call("bundle_import", {}, descriptor=file))
    finally:
        os.close(file)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hearth-owner", description=__doc__)
    parser.add_argument(
        "--socket",
        type=Path,
        default=os.environ.get("HEARTH_OWNER_SOCKET"),
        help="the core's owner socket",
    )
    parser.add_argument(
        "--credential-file",
        type=Path,
        default=os.environ.get("HEARTH_OWNER_CREDENTIAL_FILE"),
        help="private file holding the owner credential",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, run: Command, *positional: str, help: str) -> argparse.ArgumentParser:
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

    sub = command("agent-add", _register, help="register an agent identity")
    sub.add_argument("--name", required=True)
    sub.add_argument(
        "--provider",
        required=True,
        help="model provider behind the agent: none, unknown or provider:<name>",
    )
    sub.add_argument("--write-scope", action="append", default=[])
    sub.add_argument("--uid", type=int, help="the only uid it may connect from; see agent-bind")
    sub.add_argument("--credential-out", type=Path, required=True)
    sub = command("agent-rotate", _rotate, "agent", help="replace an agent credential")
    sub.add_argument("--credential-out", type=Path, required=True)
    command("agent-disable", _run("agent_disable", agent_id="agent"), "agent", help="disable")
    sub = command(
        "agent-bind",
        _run("agent_bind", agent_id="agent", uid="uid"),
        "agent",
        help="register the agent's uid, as the core sees it; ends its open sessions",
    )
    sub.add_argument("--uid", type=int, required=True)
    command(
        "agent-unbind",
        _run("agent_unbind", agent_id="agent"),
        "agent",
        help="remove the agent's uid; a separated core then refuses the agent",
    )
    command("status", _status, help="show whether the core keeps agents apart")
    command(
        "agent-provider",
        _run("agent_provider", agent_id="agent", model_provider="provider"),
        "agent",
        "provider",
        help="change the model provider behind an agent",
    )
    command("agents", lambda c, a: _show(_list(c, "agent_list")), help="list agents")
    command("purpose-add", _run("purpose_add", purpose="purpose"), "purpose", help="register")
    command("provider-add", _run("provider_add", recipient="provider"), "provider", help="register")

    sub = command(
        "memory-add",
        lambda c, a: _show(c.call("memory_add", {"scope": a.scope, **_content(a)})),
        help="record your own statement",
    )
    sub.add_argument("--scope", required=True)
    content(sub)
    sub = command(
        "memory-update",
        lambda c, a: _show(
            c.call(
                "memory_update",
                {
                    "memory_id": a.memory,
                    "expected_version": a.expected_version,
                    **_content(a),
                },
            )
        ),
        "memory",
        help="add a version",
    )
    sub.add_argument("--expected-version", type=int, required=True)
    content(sub)
    sub = command(
        "memory-get",
        lambda c, a: _show(
            c.call("memory_get", _given({"memory_id": a.memory, "version": a.version}))
        ),
        "memory",
        help="show",
    )
    sub.add_argument("--version", type=int)
    command(
        "memory-history",
        lambda c, a: _show(_list(c, "memory_history", memory_id=a.memory)),
        "memory",
        help="all versions",
    )
    sub = command(
        "memory-search",
        lambda c, a: _show(_list(c, "memory_search", **_given({"query": a.query}))),
        help="search",
    )
    sub.add_argument("--query")
    for name, status in (("memory-confirm", "user_confirmed"), ("memory-dispute", "disputed")):
        sub = command(
            name,
            _mark(status),
            "memory",
            help=f"mark one version {status}; shares nothing",
        )
        sub.add_argument("--version", type=int, required=True)
    command("memory-delete", _run("memory_delete", memory_id="memory"), "memory", help="delete")

    command("requests", lambda c, a: _show(_list(c, "request_list")), help="pending requests")
    command(
        "request-deny", _run("request_deny", access_request_id="request"), "request", help="refuse"
    )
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
    command("grants", lambda c, a: _show(_list(c, "grant_list")), help="list grants")
    command("grant-revoke", _run("grant_revoke", grant_id="grant"), "grant", help="revoke")
    sub = command("audit", _audit, help="audit log")
    sub.add_argument("--after", type=int, default=0)
    sub.add_argument("--limit", type=int, default=1000)

    sub = command(
        "source-authorize",
        _authorize_source,
        "label",
        help="allow one folder to be scanned",
    )
    sub.add_argument("path", type=Path)
    sub.add_argument("--scope", required=True)
    sub.add_argument("--kind", choices=model.KINDS, default="project_context")
    command("source-revoke", _run("source_revoke", root_label="label"), "label", help="stop scans")
    command(
        "import-markdown",
        _import_markdown,
        "label",
        help="scan an authorised folder",
    )
    sub = command(
        "export",
        _export,
        help="write a bundle",
    )
    sub.add_argument("destination", type=Path)
    sub = command(
        "import",
        _import_bundle,
        help="merge a bundle",
    )
    sub.add_argument("source", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.socket is None:
        parser.error("--socket or HEARTH_OWNER_SOCKET is required")
    if args.credential_file is None:
        parser.error("--credential-file or HEARTH_OWNER_CREDENTIAL_FILE is required")
    try:
        core_uid = configured_core_uid()
    except ValueError as error:
        parser.error(str(error))
    try:
        core = CoreClient(args.socket, "owner", read_credential(args.credential_file), core_uid)
        try:
            args.run(core, args)
        finally:
            core.close()
        return 0
    except HearthError as error:
        print(printable(error.as_dict()), file=sys.stderr)
    except BundleError as error:
        print(f"hearth-owner: {error.code}", file=sys.stderr)
    except CredentialFileError as error:
        print(f"hearth-owner: {error}", file=sys.stderr)
    except (OSError, UnicodeError) as error:
        print(f"hearth-owner: {type(error).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
