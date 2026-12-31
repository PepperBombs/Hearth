"""Configurations that make an MCP client start Hearth, one for each kind of client.

They name programs and files and never hold a credential. Nothing is written: what is
printed goes into the client's own file, which only its user should change.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from .credentials import CredentialFileError, read_credential
from .model import MAX_UID

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# Clients replace these in a value, so it would not arrive as it was written.
_REPLACED = re.compile(r"\$\{|\{env:|\{file:")

Command = list[str]
Environment = dict[str, str]


def _servers(kind: bool = False, tools: bool = False) -> Callable[..., str]:
    """The common form, ``mcpServers``, and what some clients want besides."""

    def render(name: str, command: Command, environment: Environment) -> str:
        server: dict[str, object] = {"type": "stdio"} if kind else {}
        server |= {"command": command[0], "args": command[1:], "env": environment}
        if tools:
            server["tools"] = ["*"]
        return _json({"mcpServers": {name: server}})

    return render


def _opencode(name: str, command: Command, environment: Environment) -> str:
    server = {"type": "local", "command": command, "environment": environment}
    return _json({"mcp": {"servers": {name: server}}})


def _codex(name: str, command: Command, environment: Environment) -> str:
    lines = [f"[mcp_servers.{name}]", f"command = {_toml(command[0])}"]
    lines.append(f"args = [{', '.join(map(_toml, command[1:]))}]")
    if environment:
        pairs = ", ".join(f"{key} = {_toml(value)}" for key, value in environment.items())
        lines.append(f"env = {{ {pairs} }}")
    return "\n".join(lines) + "\n"


def _json(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _toml(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # the same escapes, and no control characters


# Each client, where its configuration belongs, and how it is written. From the clients' own
# documentation; docs/MCP.md says which were tried.
CLIENTS: dict[str, tuple[str, Callable[..., str]]] = {
    "claude-code": (".mcp.json of a project; or claude mcp add-json", _servers(kind=True)),
    "claude-desktop": ("claude_desktop_config.json", _servers()),
    "codex": ("~/.codex/config.toml", _codex),
    "copilot": ("~/.copilot/mcp-config.json", _servers(kind=True, tools=True)),
    "cursor": ("~/.cursor/mcp.json", _servers(kind=True)),
    "opencode": ("opencode.json, version 2", _opencode),
    "generic": ("the client's file with mcpServers", _servers()),
}


def render(client: str, name: str, command: Command, environment: Environment) -> str:
    """The configuration. Raises ValueError for what no client could pass on unchanged."""
    if not NAME.fullmatch(name):
        raise ValueError("the server's name may have letters, digits, - and _")
    for value in (*command, *environment.values()):
        if _REPLACED.search(value) or not value.isprintable():
            raise ValueError("a path has characters that a client would change")
    return CLIENTS[client][1](name, command, environment)


def show(client: str, name: str, command: Command, environment: Environment) -> None:
    text = render(client, name, command, environment)
    print(f"For {CLIENTS[client][0]}:", file=sys.stderr, flush=True)
    sys.stdout.write(text)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="hearth-mcp",
        description="Without arguments: the MCP server, as a client starts it.",
    )
    sub = parser.add_subparsers(dest="action", required=True).add_parser(
        "config", help="print the configuration that makes a client start it"
    )
    sub.add_argument("--client", choices=CLIENTS, required=True)
    sub.add_argument("--name", default="hearth", help="of this server in the client")
    for option, variable in (
        ("--socket", "HEARTH_AGENT_SOCKET"),
        ("--credential-file", "HEARTH_AGENT_CREDENTIAL_FILE"),
    ):
        given = os.environ.get(variable)
        sub.add_argument(option, type=Path, default=given, required=given is None)
    sub.add_argument("--core-uid", type=int, default=os.geteuid(), help="by default, yours")
    args = parser.parse_args(arguments)
    if not 0 <= args.core_uid <= MAX_UID:
        parser.error("--core-uid is not a uid")
    socket, credential = args.socket.absolute(), args.credential_file.absolute()
    try:
        read_credential(credential)  # only whether hearth-mcp could
        show(
            args.client,
            args.name,
            # -I: the directory a client starts it in can hold modules of any name.
            [sys.executable, "-I", "-m", "hearth.mcp_server"],
            {
                "HEARTH_AGENT_SOCKET": str(socket),
                "HEARTH_AGENT_CREDENTIAL_FILE": str(credential),
                "HEARTH_CORE_UID": str(args.core_uid),
            },
        )
    except (CredentialFileError, ValueError) as error:
        print(f"hearth-mcp: {error}", file=sys.stderr)
        return 2
    return 0
