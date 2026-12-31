# Hearth

*A home for your digital self.*

Hearth is a local-first personal server project that one person owns and can host themselves. You can change models and agents and still keep your own data, memories, identity and applications.

**This is the Phase 3 development version, for synthetic data only.** A separate core process is the only one that opens the database. The MCP service, the owner commands and the local web entry reach it through two restricted Unix sockets. The [local demo](docs/DEMO.md) starts with one command. When the core and an agent run as the same system user, [the agent can still read the database directly](docs/SECURITY.md). Hearth-Spaces.html was not received. Open source is the goal; the license is still to be chosen.

## Phase 3: two agents, one memory

Two MCP clients can share one Hearth. One proposes something worth keeping. You correct, approve or reject it, and share one exact version with
the other, which finds and cites it in a new session. Nothing is shared by itself, and you can withdraw it at any time. That stops new access. It
does not take back what a client already received.

```sh
python3.11 -m venv .venv && .venv/bin/pip install -e .
./hearth-demo start                               # prints the address and a sign-in code
./hearth-demo disconnect notes-agent              # the sample agent has one of the two places
./hearth-demo connect laptop --provider provider:example --purpose "project work" --propose-scope project:demo
./hearth-demo client-config laptop --client claude-code
```

Then follow [Connect your own MCP client](docs/MCP.md). If you have used Hearth before, read [Upgrade to Phase 3](docs/UPGRADE.md) first: every
approval has to be given once more. What was tested is in the [roadmap](docs/ROADMAP.md#phase-3--outside-mcp-clients).
With a real model that is one small model in one client and a few questions. Other models and clients are still open.

## Reading order

- [Vision](docs/VISION.md) and [product requirements](docs/PRD.md) define the experience and its boundaries.
- [Roadmap and acceptance](docs/ROADMAP.md) lists the next test scenarios that can be reproduced.
- [Architecture](docs/ARCHITECTURE.md) and [security](docs/SECURITY.md) describe the intended data flows and trust boundaries.
- [IPC contract](docs/IPC.md) defines the interface between the core and its clients.
- [Ember interface](docs/EMBER_IPC.md) defines the interface between the gateway and Ember, and how to install and start the local model.
- [Phase 1.5 isolation environment](docs/ISOLATION_ENV.md) explains how to run the core, the owner commands and the agents under different uids in a user namespace, and documents the unprivileged synthetic verification layout, socket contract assumptions, and permission-separation checks.
- [Web interface](docs/WEB_API.md) defines the interface between the browser and the local gateway, for front-end development.
- [Data adapters](docs/DATA_ADAPTERS.md) explains the Markdown scan rules and the bundle format.
- [Decisions](docs/DECISIONS.md) tells constraints, technical proposals and experimental results apart. The [research](docs/RESEARCH.md) gives the evidence.
- [Local demo](docs/DEMO.md) explains how to start, stop and look around.
- [Connect your own MCP client](docs/MCP.md): register an agent, configure a client, share, withdraw, troubleshoot.
- [Upgrade to Phase 3](docs/UPGRADE.md): every approval has to be given once more.
- [MCP design](docs/MCP_DESIGN.md): who receives what, and the limits.

## Install and test

Python 3.11 is required. Run this in the root of the repository.

```sh
python3.11 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/mypy
.venv/bin/ruff check src tests isolation tools
```

## Try the core alone

To chat and manage memories in the browser, follow the [local demo](docs/DEMO.md). **The commands in this section start only the core**: no web page, no sign-in code and no model. The data directory has nothing to do with the demo either.

In every terminal, first change to the root of the repository and activate the environment. A new terminal does not inherit it:

```sh
. .venv/bin/activate
```

The database, the sockets and the credentials live outside the repository. The data directory and the runtime directory must not contain each other, and no other user may be able to write to the parent directory of either. Credentials are written only to newly created 0600 files and never shown in the terminal.

```sh
mkdir -m 700 ~/hearth-demo
hearth-core init --data-dir ~/hearth-demo/data --credential-out ~/hearth-demo/owner.credential
hearth-core serve --mode single-user --data-dir ~/hearth-demo/data --runtime-dir ~/hearth-demo/run
```

`serve` runs in the foreground and is usable once `hearth-core: ready` appears. Stop it with Ctrl-C or SIGTERM. In another terminal, activate the environment in the same way, then:

```sh
export HEARTH_OWNER_SOCKET=~/hearth-demo/run/owner/owner.sock
export HEARTH_OWNER_CREDENTIAL_FILE=~/hearth-demo/owner.credential
hearth-owner purpose-add "project handover"
hearth-owner agent-add --name agent-a --provider none \
  --propose-scope project:demo --credential-out ~/hearth-demo/agent-a.credential
```

`--mode single-user` does not isolate agents. `hearth-owner status` shows the current mode and what it means. When each agent has its own system user, use `--mode separated`; the owner then registers the uid of every agent. See the [IPC contract](docs/IPC.md).

`none` means that no recipient is declared: this agent can only propose, and cannot read anything. Print the configuration for a client with `hearth-mcp config`; the steps are in [MCP](docs/MCP.md). Each agent uses its own credential file. Never give the owner credential to an agent.

**Upgrading from Phase 1.** The database file must be named `hearth.db`. Pass the directory it is in as `--data-dir`. The data stays the same; the schema is migrated automatically, after a backup. `serve` now requires `--mode`. `HEARTH_DB`, `--db` and `hearth-owner init` have been removed. While the core is stopped, `hearth-core migrate` runs the migration on its own; `serve` also runs it at startup.

An agent registered with `--may-request-access` can ask for access with `access_request`. The owner lists requests with `hearth-owner requests`, reviews one with `hearth-owner grant-approve --request <id>` and types `approve` to approve it, and withdraws with `hearth-owner grant-revoke <id>`. For the other commands see `hearth-owner --help`.
