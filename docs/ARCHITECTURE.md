# Architecture

This document is a design proposal. The parts implemented in Phase 1 to 3, and where they differ, are listed below. The rest is not implemented yet.

| Module | Responsibility | Process |
| --- | --- | --- |
| `contracts.py`, `protocol.py`, `methods.py`, `wire.py` | Shared types, frames, method allowlists, passing descriptors | Both sides |
| `core_cli.py`, `runtime.py`, `server.py` | Startup, locks, directory checks, connections and shutdown | Core |
| `gate.py`, `dispatch.py` | Serial gate, argument validation and dispatch of methods | Core |
| `storage.py`, `migrations/` | Connections, write transactions and schema migrations | Core |
| `core.py`, `policy.py`, `audit.py` | Authentication, authorization decisions, audit | Core |
| `agent_service.py`, `owner_service.py` | What agents and the owner can each do | Core |
| `proposals.py` | Agents' proposals, notes on conflicts and the owner's decisions, stored apart from memories | Core |
| `matching.py` | Compares text word by word; shared by the core and Ember | Core, Ember |
| `transfer.py`, `integration.py` | Comparison on import, snapshots, calling the adapters on descriptors | Core |
| `client.py`, `mcp_server.py`, `owner_cli.py` | Thin clients that do not import the storage module | Clients |
| `client_config.py` | Prints the configuration for MCP clients, see [MCP](MCP.md) | Client |
| `ember/agent.py`, `memory.py`, `store.py` | Tool loop, reading through the agent channel, a conversation database that stores only references | Ember |
| `ember/server.py`, `client.py`, `sockets.py` | Interface between the gateway and Ember, see [EMBER_IPC](EMBER_IPC.md) | Ember |
| `ember/inference.py`, `inference_cli.py`, `setup.py` | Client and launcher of the inference service, and installation of pinned versions | Ember, inference service, at installation |
| `web/app.py`, `login.py`, `static.py` | Checks and routing of the HTTP entry, sign-in codes and sessions, static files, see [WEB_API](WEB_API.md) | Gateway |
| `web/owner.py`, `web/ember.py` | Clients of the owner channel and of the Ember socket | Gateway |
| `isolation/demo.py` | Starts, checks and stops all services; registers outside clients and starts `hearth-mcp` under their uid, see [DEMO](DEMO.md) | Supervisor process, client |
| `adapters/` | Reading and writing files | Core; the owner command uses only its functions for opening and publishing files |

```text
hearth-owner ── owner.sock ─┐
                            ├→ hearth-core → authentication → authorization → audit → SQLite
hearth-mcp ──── agent.sock ─┘        └ serial gate: recheck, audit, write the response

browser ─ 127.0.0.1 ── hearth-web ─┬─ owner.sock ──→ hearth-core
                                   └─ ember.sock ──→ hearth-ember ─┬─ agent.sock ─────→ hearth-core
                                                                   └─ inference.sock ─→ local model
```

**Implemented.** The core has SQLite to itself; the interface is in the [IPC contract](IPC.md). There is one thread per connection, and all transactions pass through the same serial gate, the owner first. The temporary deviation of Phase 1, in which the stdio process opened the database directly, has been removed, and there is no fallback. The gateway of Phase 2 is one more thin client of the owner channel and makes no permission decisions itself. Ember is an ordinary agent; the gateway gives it only the user's text and the conversation identifier. The outside MCP clients of Phase 3 take the same `hearth-mcp` path, without a socket or permission checks of their own, see [MCP_DESIGN](MCP_DESIGN.md).

**Partly verified.** The core starts in `single-user` or `separated` mode. Separated mode binds each agent to one uid. The bindings are stored in the `agent_uids` table and checked by `core.py` within every transaction. Socket modes, group ownership and peer uids are configured as in a separated deployment, and were verified under different uids within a user namespace. Deployment with real host accounts is not verified; for the conditions see [decision 010](DECISIONS.md).

Other differences: idempotency keys, confidence, sensitivity levels, validity periods of memories, sync cursors and attachments are not implemented. There are no indexes or other derived data.

What follows is the target design. Start with a modular monolith, in which one set of core use-case services enforces the policy uniformly. Data and audit can be written to disk in the same local transaction. Untrusted code runs outside the monolith. Splitting it into services is considered only when there is contention for resources or a need for separate failure domains.

```text
Owner UI ── trusted approval ─┐
Local MCP bridge ────────────┼→ Identity → Policy / Use cases → Memory + Audit → SQLite
Source importer / Jobs ──────┘                   ↓
                                   Delivery gate → Recipient
```

## Interfaces and boundaries

Define versioned requests, responses and errors first, then the transport. A trusted launcher binds the local stdio bridge to a registered identity, and the bridge accesses the core through restricted local IPC. Call arguments cannot declare the caller's own identity. All entries share the request ID, the purpose and the idempotency key. Restricted principals cannot enumerate resources.

| Use case | Constraints |
| --- | --- |
| memory.write / update | Owner only. Writes the source, version and assertion status. An update carries the expected version, and a conflict overwrites nothing. Agents can only propose, see [decision 029](DECISIONS.md) |
| memory.get / search | Limited by object, field, purpose, recipient and result budget, and passes the same delivery check |
| grant.issue / revoke | Owner channel only. Checks the approved content and the current version. Revoking is idempotent |
| source.import / archive.export | Read-only import within authorized directories. Export is authorized separately. The archive format carries a version and an integrity manifest |

MCP exposes only the permitted business tools. Background jobs verify identity and authorization again on every run. Future models, memory engines, protocols and Spaces are connected through adapters and may not take database handles directly. Whether A2A suits tasks between people is to be verified later.

## Data life cycle

- Source stores the reference to the original object, the source principal, the time of collection, the revision and a content digest. Markdown uses the source ID, the normalized relative path and the content digest to recognize replays. Original text is always treated as untrusted input.
- Memory and Revision separate the stable ID from the version. Content types include events, facts, preferences, decisions, relations, project context, goals and temporary working memory. Stored separately are how it was produced, the assertion status, references to evidence, the time it happened, confidence, scope, sensitivity level, visibility and validity period. User statements, AI inferences and external records can describe the same kind of content.
- The sync cursor advances with successful writes. Historical versions are linked by replacement relations, and contradictory candidates exist side by side. The temporary layer is cleared on expiry, the long-term layer is revised explicitly, and the raw layer follows the retention policy of its source. Summaries, vectors and indexes must be rebuildable and record all their dependencies.
- Grants, withdrawal states and the audit log are persistent. Domain changes, index updates or invalidation marks, and audit records are committed atomically. Migrations back up first, stop writes on failure, and check grants again according to the recovery procedure.
- SQLite on a local disk is proposed, with search by authorized set. At first the permitted records can be scanned exactly; a partitioned FTS5 is enabled only after word segmentation and isolation have been confirmed. Taking the top K of the whole database and filtering afterwards is forbidden. A vector engine must be able to restrict the candidate range and support deletion, otherwise it is not used.
- For migration, versioned JSONL, attachments and a manifest are proposed. An import first validates structure, references and conflicts, then writes to disk in one transaction; credentials do not migrate with the bundle. For recovery and withdrawal see the [security design](SECURITY.md).
