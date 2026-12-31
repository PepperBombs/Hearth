# Shared memory through MCP · design

2026-12-31 · Phase 3, issues 9 and 10. This is the design the implementation follows. What is
built and tested is in [ROADMAP](ROADMAP.md), how to connect a client is in [MCP](MCP.md).
Synthetic data only, see [decision 010](DECISIONS.md).

## What exists and what is missing

| Need | At the baseline | Missing |
| --- | --- | --- |
| Local stdio server | `hearth-mcp`, a thin client of the agent socket. No permission logic of its own | Guidance for a model, a way to learn its own purpose and scopes, a connection flow, client examples |
| Separate identities | One credential per agent, stored as a digest. In separated mode one uid per agent | A flow that puts a new credential in place for a client, and a way to remove it |
| Read, disclose | Grants for one version, set of fields, purpose, recipient and time | Nothing in the core. See [point 4](#4-can-the-existing-permissions-express-this) for agents without a declared provider |
| Propose | `memory_add` and `memory_update` write a claim directly, in scopes fixed at registration | A proposal that waits for the owner, and a permission for it that can be given and withdrawn |
| Review | Confirm, dispute, delete | Correct, reject, conflicts, where a text came from |
| Version rules | A grant never extends to a new version | B is not told that the text is one approved version and may be old |
| Withdrawal, audit | Immediate, audited, survives a restart | Which proposal an audit row is about |

## How a client's stdio process reaches the core

The MCP client is an ordinary program of the owner. It starts one child process and talks to it over
stdin and stdout. Nothing else is added: no TCP, no new socket, no exception in the core.

**Separated** (the demo's layout). The child is the launcher of the isolation environment:

```text
MCP client, the owner's own uid
  └ hearth-demo mcp <agent>        same uid; enters the user namespace
      └ hearth-mcp                 the agent's uid, no new privileges, own PID namespace
          └ agent.sock → core      the kernel reports the agent's uid, the core compares it
```

The core keeps checking the peer uid against the uid registered for that agent. The credential
file belongs to the agent's uid in a directory with mode 0700, and is never opened by the client.
The layout has two identities for outside agents, `agent-a` and `agent-b`. The layout of
Phase 2 is not changed, so two clients is the most one demo can hold, and the sample agent
occupies one of them until the owner disconnects it.

**Single user** (`hearth-core serve --mode single-user`). The child is `hearth-mcp` itself, with the
uid of the core. There is no isolation, and `hearth-owner status` says so.

| | Separated | Single user |
| --- | --- | --- |
| A's server process uses B's credential | Refused: uid does not match | Works |
| A's server process reads B's credential file or the database | Refused by the kernel | Works |
| Another system user connects | Refused | Refused |
| **A program under the owner's account**, the MCP clients included, starts the launcher for another agent or for the owner | **Works** | Works |
| Such a program reads what a client keeps: its history, its memory, its configuration | Works | Works |

The fourth row is the honest limit. The owner's account owns the user namespace, so whatever runs under it
can become any identity in it. A client that can run shell commands is such a program. The
separation protects against a mistaken or misbehaving *server process* and against credentials
that lie around readable. It is **not** protection against a hostile client under the owner's account.
That needs a host account per client, which is unverified. This is one more reason for the ban on real data.

## 1. Who receives the content

An answer from `hearth-mcp` is in the hands of the client the moment it is written. So the
**external client itself is the recipient**, whatever it does next.

- Access is decided by the registered identity (credential, and uid in separated mode) and the owner's
  grants. By nothing else.
- The model or provider behind a client is a **declaration by the owner**, given with
  `--provider provider:<name>`. Hearth cannot see which model a client uses. The command, the approval
  preview, the interface contract and the page say "declared by you, not checked".
- What a client says about itself is ignored: `clientInfo` is neither used nor stored, tool
  arguments cannot name the caller, and an unknown argument is refused. `recipient` in
  `memory_disclose` names a target that needs a grant of its own, so it can only narrow. `purpose` is audited
  and has to equal the granted one.
- The declaration is still worth something: a grant names it, the approval shows it, and changing it
  (`agent-provider`) ends all access until the owner approves again. A client that is switched to another
  model **without telling Hearth keeps its access**. The owner has to change the declaration.

## 2. Every way out

"Read" is a live `read` grant to the agent, "disclose" a live `disclose` grant to its declared provider, for the
same version, field and purpose. The table is for an agent registered as external. Each row
has a test that runs all four states.

| Way out | Neither | Read only | Disclose only | Both |
| --- | --- | --- | --- | --- |
| `memory_search`: items, title, snippet, ids, `total`, cursor | `total` 0, no items, as in an empty store | same as neither | same as neither | Items with the fields that **both** grants name. Only those are searched and counted |
| `memory_list` | same | same | same | same rule |
| `memory_get` | `not_found` | `not_found` | `not_found` | The fields, if both grants name all that were asked for, else `not_found` |
| `memory_disclose` to a third party | `not_found` | `not_found` | `not_found` | `not_found`, unless a further grant names that party |
| `memory_propose` | `recorded` | `recorded` | `recorded` | `recorded`. Never says that something similar exists |
| `memory_propose_update` | `not_found` | `not_found` | `not_found` | `recorded`. Never says that the base is old |
| `access_request` | `recorded` | `recorded` | `recorded` | `recorded`. The same for an id that does not exist |
| `memory_add`, `memory_update` | `forbidden`, `not_found` | same | same | same: an external agent never has a write scope |
| `agent_profile` | Its own registration: name, purpose, scopes | same | same | same. No counts, no ids of memories |
| Tool list, server instructions | Fixed text and its own registration | same | same | same |
| Errors | A fixed text for each code and a random request id | same | same | same |
| Resources, prompts, notifications, logging, sampling | Not offered. Asking is a protocol error | same | same | same |
| stderr of `hearth-mcp` | An error code or the name of an exception class | same | same | same |

`memory_propose` and `memory_propose_update` also need permission to propose, otherwise `forbidden` or
`not_found`. A missing record, a record without a grant and a version without a grant give the same answer,
apart from the request id. The reason is in the audit only.

Not measured: how long an answer takes. The time of a search grows with what the agent may read, not with what
is stored, but this was not verified.

## 3. What withdrawal does

It binds what Hearth delivers after it. The core's gate already guarantees that nothing based on
a withdrawn grant is written once the withdrawal has returned. **It cannot recall anything.** The client has the text in
its conversation, perhaps in its own memory or on its provider's servers. The command and the page say this
where the owner stops sharing.

Read, disclose and propose are withdrawn one by one. Withdrawing read or disclose stops reading at the next request, also in
an open session. Withdrawing propose stops new proposals and leaves the waiting ones to the owner. Disabling
the agent ends all three and its credential.

## 4. Can the existing permissions express this?

Almost. `policy.readable` already asks for both grants whenever a provider is declared, and refuses
an `unknown` one. Two things cannot be expressed.

**An agent registered with `--provider none` reads with a read grant alone.** `none` says that no model
is behind it. For an external client that contradicts point 2.

| Option | Cost | |
| --- | --- | --- |
| **A. An agent can be registered as external.** The core then refuses `none` as its provider and refuses it write scopes. Fixed at registration | One column with default 0. Stored grants, the IPC version, Ember, the sample agent and the existing tests stay as they are. An agent registered as before is still under the old rule, also over `hearth-mcp` | **Recommended and implemented** |
| B. Every agent on the agent channel needs both grants | `none` loses its meaning. Every stored grant of such an agent stops working and needs a second approval. Changes what `memory_get`, `memory_search` and `memory_list` return with a read grant alone, and breaks `test_e2e.py`, `test_ipc.py`, `test_core.py`, `test_isolation_real.py` and others built on that rule | Not done. Needs a decision |
| C. Only the connection flow refuses `none` | No change in the core, but the rule is then a habit of one command | Too weak |

**Proposing is not a permission yet.** Write scopes allow a claim to be stored directly, and are fixed at
registration. The addition is a table of scopes an agent may propose in, which the owner can change at any time.

Phase 2's isolation, Ember and the meaning of all stored rows do not change.

## Proposals

A proposal is kept apart from the memories. It cannot be found, shared or exported, and no agent can read it back,
not even its author.

```text
pending ──approve──→ approved    text as proposed, author stays the agent, confirmed by the owner
        ──correct──→ corrected   the owner's text, author is the owner
        ──reject───→ rejected    no memory is made or changed
```

- An approval creates a memory, or the next version of one. The version is `user_confirmed`. The owner's
  view of it has an `origin`: the proposal, the agent and whether it was corrected. The proposal keeps the original
  text. `evidence` is carried over unless the owner changes it. The memory belongs to the owner, so the agent cannot update
  it directly.
- **The approval is bound to what was shown.** The review has a digest over the proposal, the current
  version of its target and all conflicts. If any of them has changed, approving fails with `conflict` and the owner
  has to look again.
- Approving shares nothing with anybody, not with the author either.
- An update names a memory and the version it is based on. The agent must be able to read exactly that version
  at that moment.
- The same proposal sent twice by one agent while the first waits is kept once. The answer is the same.
- At most 50 wait for each agent.
- Deleting a memory also deletes the proposals it came from or that were to change it. The owner can delete a proposal at
  any time. A rejected one stays until then.

### Conflicts

Found when the owner looks, never when the agent proposes. All of them are shown, none is resolved by itself.

| Kind | Meaning |
| --- | --- |
| `newer_version` | The target has changed since the version the proposal is based on |
| `other_proposal` | Another waiting proposal is for the same memory, or has the same scope and title |
| `same_title` | A memory in the same scope already has this title |

Titles are compared as search does it, ignoring case and width. **Contradictions under different titles are not
found.** The owner can approve, correct, reject, or save a new proposal as the next version of a memory listed
under `same_title`. The other proposal then keeps waiting and shows `newer_version` or `same_title`.

## What B sees of a version

A grant names one version. The rule that an agent is not told about versions it may not read stays
([decision 008](DECISIONS.md)), so B cannot be told that its version is old. It is told, always and in
the same words, that this is not known:

| State | B gets |
| --- | --- |
| v1 shared, nothing newer | v1, `version` 1, `newer_shared_version` null, and the fixed `version_note` |
| Owner makes v2, B's grant is for v1 | **Exactly the same.** v2 by number is `not_found`, like any missing version |
| Owner also shares v2 | v2, and v1 with `newer_shared_version` 2 |
| Owner withdraws v1 | v1 is `not_found` |

`version_note` says that each item is the version the owner approved, that Hearth does not say whether a newer
one exists, and that it must not be presented as current without saying so. So nothing old is presented as current,
and nothing is given away.

The owner is told instead. Approving an update lists the grants that still cover older versions, and the owner has to
say whether to stop them (`revoke_older_grants`). They are stopped in the same transaction.

## Tools

The list depends on the registration. An external agent gets the first nine. An agent registered as
before gets the seven it always had, and the two proposal tools and `agent_profile` once it may propose. Hiding a tool is
guidance only. The core checks every call.

| Tool | Input | Output |
| --- | --- | --- |
| `memory_search` | `query`; `purpose`, `scope`, `limit`, `cursor` optional | `total`, `items` with `memory_id`, `version`, `newer_shared_version` and `fields`, `next_cursor`, `version_note` |
| `memory_list` | the same without `query` | the same |
| `memory_get` | `memory_id`, `version`, `fields`; `purpose` optional | `fields`, `version`, `newer_shared_version`, `purpose`, `recipient`, `version_note` |
| `memory_propose` | `scope`, `kind`, `title`, `body`; `evidence`, `occurred_at` optional | `status: recorded` |
| `memory_propose_update` | `memory_id`, `base_version`, `kind`, `title`, `body`; `evidence`, `occurred_at`, `purpose` optional | `status: recorded` |
| `access_request` | as before; `purpose` optional | as before |
| `memory_disclose` | as before; `purpose` optional | as `memory_get` |
| `agent_profile` | none | `name`, `external`, `declared_provider`, `purpose`, `propose_scopes`, `write_scopes` |
| `memory_add`, `memory_update` | as before | as before. Not listed for external agents |

**Purpose.** A client in an ordinary conversation cannot guess the purpose a grant is bound to. The owner sets
one for each agent, and it is used when a call names none. A purpose in the call still has to match the grant.

**When a client uses them.** The server instructions and descriptions ask it to search when earlier decisions,
preferences or project context matter, and to propose only durable decisions, not everything that was said. Whether it does so is up to
the client and its model. Results are reported in three groups: protocol checks by a script, a scripted stand-in that
chooses tools, and tools chosen by a real model in a real client.

## Owner methods

| Method | Purpose |
| --- | --- |
| `agent_add` | New and optional: `external`, `purpose`, `propose_scopes` |
| `agent_purpose` | Set the purpose used when a call names none |
| `agent_proposing` | Give or withdraw proposing in one scope |
| `proposal_list`, `proposal_get` | Waiting and decided proposals; one with its conflicts and digest |
| `proposal_approve` | With the digest, optionally a corrected text, optionally as the next version of a listed memory |
| `proposal_reject`, `proposal_delete` | |

The gateway passes these on under `/proposals` and `/agents/{id}/…`, see [WEB_API](WEB_API.md). It decides nothing itself.

## Migration 3

Additions only: a column `agents.external` with default 0, tables `agent_purposes`, `agent_propose_scopes` and `proposals`, and a
column `audit_events.proposal_id`. No stored row changes its meaning. As with every migration the database is copied first. An
older program refuses the migrated database. The portable format stays at version 1, and proposals, like access requests, are not in it.

## Which files change

| Part | Files |
| --- | --- |
| Core | `migrations/0003_proposals.sql`, `proposals.py` (new), `agent_service.py`, `owner_service.py`, `methods.py`, `dispatch.py`, `model.py`, `audit.py`, `transfer.py` |
| Client side | `mcp_server.py`, `client_config.py` (new), `owner_cli.py` |
| Demo | `isolation/demo.py`, `isolation/real_core.py`: connect, disconnect, `mcp`, client configuration |
| Gateway | `web/owner.py`, `web/app.py`, `tools/web_fixture.py`, `tests/web_contract.py` |
| Page | `web/`, by the page's own branch |
