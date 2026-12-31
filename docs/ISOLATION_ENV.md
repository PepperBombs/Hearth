# Phase 1.5 Unprivileged Isolation Verification Environment

Status (2026-12-30): implemented and verified on the development host, in an
unprivileged user namespace, with synthetic data only. It covers two things:

- `verify-separation` checks the layout with a test-only fake listener. It says
  nothing about authentication.
- `bootstrap` and `serve` run the real core, `hearth-owner` and `hearth-mcp` as
  `core`, `owner`, `agent-a` and `agent-b`. `tests/test_isolation_real.py`
  exercises them; see [Real processes](#real-processes).

Neither is a deployment with host accounts. Phase 2 added two identities, `ember` and
`inference`; see [Identities added in Phase 2](#identities-added-in-phase-2).

## Purpose and scope

The environment provides:

- a reproducible, unprivileged runtime layout for the identities `core`,
  `owner`, `agent-a`, `agent-b`, `ember` and `inference`;
- a single-user development layout and a separated layout with real distinct
  kernel UIDs and primary GIDs using an unprivileged Linux user namespace;
- separate `owner` and `agent` channel groups used only for channel directory
  and socket access (the agents' own directories and credentials use their own
  primary groups, not the shared channel group);
- a role launcher (`run-role`) that starts arbitrary commands as one identity
  without root, sudo, setuid binaries, or host configuration changes, and
  preserves stdin, stdout, stderr, and exit status;
- permission checks that actually attempt, from each identity, to read files,
  list directories, create/rename entries, and connect to Unix sockets, plus
  positive controls;
- tests using only the Python standard library.

It does not reimplement Hearth: `bootstrap` and `serve` run the programs of
`src/hearth`. The fixture files of `prepare` are only for permission checks.

## IPC contract version 1

The environment layout and launcher align with the Hearth 1.5 IPC contract,
version 1, of 2026-12-30:

- **Processes.** One core process is the only process that opens SQLite. MCP
  stdio processes and the owner CLI are thin clients. There is no
  direct-database mode or fallback in either client.
- **Sockets.** Two Unix stream sockets live outside the data directory:
  `<runtime>/agent/agent.sock` and `<runtime>/owner/owner.sock`.
  Single-user development uses directories `0700` and sockets `0600`.
  Separated deployment uses distinct OS users for core, owner, and agents.
  Socket files are `0660`, owned by core with the channel's group as group
  owner. Socket directories are `0750` or `0710` with that same group. The
  core checks directory owner and mode at startup and refuses unsafe ones.
  There are no TCP listeners.
- **Framing.** A 4-byte unsigned big-endian length followed by one UTF-8 JSON
  object, maximum 1 MiB. Oversized, malformed, or late frames close only that
  connection. Connection count, handshake, and request time limits apply.
- **Handshake.** The first frame is
  `{"protocol": 1, "credential": "..."}`. The channel is determined by the
  socket, never by the client. A successful handshake binds one identity to
  the connection. Later frames carry no identity and any identity field is
  refused. Credential, agent state, and grants are rechecked on every request.
  `SO_PEERCRED` is checked against the configured UIDs and, in separated mode,
  against the one UID the owner registered for the agent. It does not replace
  the credential.
- **Requests and responses.** Requests are
  `{"id": "...", "method": "...", "params": {...}}`. Responses are
  `{"id": "...", "ok": true, "result": {...}}` or
  `{"id": "...", "ok": false, "error": {"code": "...", "message": "...",
  "request_id": "..."}}`. One request at a time per connection. Methods are an
  explicit allowlist per socket; the agent socket has only the seven existing
  agent operations. Existing error codes and no-existence-leak behavior are
  preserved.
- **Authorization and delivery.** Authorization, audit, and the delivery gate
  run in core; the gate is rechecked immediately before the response is
  written. Clients cache no content.
- **Disconnects.** A disconnected client reports `unavailable`. A write whose
  response was lost reports `outcome_unknown` and is never retried
  automatically. A read needs a new connection and a new handshake.
- **Files and descriptors.** Core never opens a path sent by a client. The
  owner CLI opens a file or directory and passes a descriptor over the owner
  socket using `SCM_RIGHTS`, exactly one descriptor. The agent socket refuses
  and closes any received descriptor. Adapter entry points keep the existing
  safety rules:
  `markdown.scan_fd(root_fd: int)`,
  `portable.read_bundle_fd(fd: int)`,
  `portable.write_bundle_fd(snapshot, fd: int)`.
  The adapter does not close the descriptor.
- **Starting.** `hearth-core serve --mode <mode> --data-dir <data> --runtime-dir <runtime>`
  runs in the foreground, stops cleanly on `SIGTERM`, and writes one ready
  line to stderr only after both sockets listen. `hearth-mcp` takes only
  `HEARTH_AGENT_SOCKET`; `hearth-owner` takes only `HEARTH_OWNER_SOCKET`.
  Existing credential input methods remain. Neither client accepts a data
  directory.

The contract accepts this runtime layout: root `0711`, runtime `0711` owned by core, channel
directories `0750` owned by `core:<channel-group>`, and data directory `0700`
owned by core. Core uses its supplementary channel groups to `chgrp` each
socket to its channel group and set mode `0660`; setgid directories are not
required. The socket environment variable names `HEARTH_OWNER_SOCKET` and
`HEARTH_AGENT_SOCKET` are confirmed. The credential variables match the code.

## Target permission layout

Separated (user-namespace) layout created by `prepare --mode userns`. The
identities have independent inner UIDs and independent primary GIDs. Two
additional channel groups grant access to the owner and agent channel
directories/sockets. On the development host, the delegated subordinate ranges
map inner IDs 1..8 for UIDs and 1..10 for GIDs as follows:

| Identity / group | Inner UID | Inner primary GID | Supplementary groups | Outer UID | Outer primary GID |
| --- | --- | --- | --- | --- | --- |
| `core` | 1 | 1 | `[5, 6]` (both channel groups) | 100000 | 100000 |
| `owner` | 2 | 2 | `[5]` (owner channel group) | 100001 | 100001 |
| `agent-a` | 3 | 3 | `[6]` (agent channel group only) | 100002 | 100002 |
| `agent-b` | 4 | 4 | `[6]` (agent channel group only) | 100003 | 100003 |

| Channel group | Inner GID | Outer GID |
| --- | --- | --- |
| `owner` channel group | 5 | 100004 |
| `agent` channel group | 6 | 100005 |

Neither agent is in the owner channel group, and neither agent is in the
other agent's primary group. Credentials and private agent directories belong
to the agent's own UID/GID, never the shared channel group. The inner ID 0 is
the namespace bootstrap/supervisor (the invoking host user, equivalent to a
host administrator for the layout); it is not one of the role identities.

| Path | Owner (inner) | Group (inner) | Mode | Notes |
| --- | --- | --- | --- | --- |
| `<root>/` | 0 | 0 | 0711 | traverse-only; outside repo |
| `<root>/isolation.json` | 0 | 0 | 0600 | paths, modes, role IDs, channel-groups; no secrets |
| `<root>/data/` | core 1 | core 1 | 0700 | only core can enter |
| `<root>/data/hearth.db` | core 1 | core 1 | 0600 | synthetic SQLite fixture, not Hearth schema |
| `<root>/runtime/` | core 1 | core 1 | 0711 | traverse-only |
| `<root>/runtime/owner/` | core 1 | owner channel 5 | 0750 | only core and owner channel enter |
| `<root>/runtime/owner/owner.sock` | core 1 | owner channel 5 | 0660 | Unix stream socket; created by core/listener |
| `<root>/runtime/agent/` | core 1 | agent channel 6 | 0750 | only core and agents in channel group enter |
| `<root>/runtime/agent/agent.sock` | core 1 | agent channel 6 | 0660 | shared by agent-a and agent-b; created by core/listener |
| `<root>/owner/` | owner 2 | owner 2 | 0700 | owner private directory |
| `<root>/owner/credential` | owner 2 | owner 2 | 0600 | synthetic token only |
| `<root>/agents/` | 0 | 0 | 0711 | root-owned traverse-only; agents cannot add, rename, or replace |
| `<root>/agents/agent-a/` | agent-a 3 | agent-a 3 | 0700 | agent-a private directory |
| `<root>/agents/agent-a/credential` | agent-a 3 | agent-a 3 | 0600 | synthetic token only |
| `<root>/agents/agent-b/` | agent-b 4 | agent-b 4 | 0700 | agent-b private directory |
| `<root>/agents/agent-b/credential` | agent-b 4 | agent-b 4 | 0600 | synthetic token only |

### Identities added in Phase 2

| Identity / group | Inner UID | Inner primary GID | Supplementary groups | Purpose |
| --- | --- | --- | --- | --- |
| `ember` | 7 | 7 | `[6, 10]` | an agent of the core, and the only client of the model server |
| `inference` | 8 | 8 | none | runs the local model and reaches no socket but its own |

The channel groups 9 (Ember) and 10 (inference) hold only who connects: `owner` carries
`[5, 9]`. The web gateway runs as `owner`, because it uses the owner channel.

| Path | Owner | Group | Mode |
| --- | --- | --- | --- |
| `<root>/runtime/ember/` | ember 7 | Ember channel 9 | 2750 |
| `<root>/runtime/ember/ember.sock` | ember 7 | Ember channel 9 | 0660 |
| `<root>/runtime/inference/` | inference 8 | inference channel 10 | 2750 |
| `<root>/runtime/inference/inference.sock` | inference 8 | inference channel 10 | 0660 |
| `<root>/owner/web/` | owner 2 | owner 2 | 0700 |
| `<root>/agents/ember/`, `<root>/agents/ember/state/` | ember 7 | ember 7 | 0700 |
| `<root>/agents/ember/credential` | ember 7 | ember 7 | 0600 |

Here the listener is not in the group of its clients, so the directory is set-group-id
and the socket inherits the group. `verify-separation` requires that `ember` cannot
read the database, the owner's credential, the gateway's login codes or another agent's
credential, that nobody but `ember` connects to the model server, and that `inference`
can read none of these and connect to nobody.

The separated layout mode is stored in manifest format `hearth-isolation/3`.
Layouts of the formats 1 and 2 are rejected with a message asking the user
to destroy and recreate them; manifests contain no credential tokens, only
paths and metadata.

Single-user layout (`prepare --mode single-user`): root and all directories
are `0700`, all files are `0600`, and sockets are `0600` when opened by core.
All identities run as the invoking host user and have the same primary
group. This mode is for local development only. It must be reported as
unverified and not isolated (shared UID), never as passing identity
separation.

## Unprivileged mechanism

The development host used for verification had only one interactive non-root user
and no CAP_SETUID/CAP_SETGID. `sudo`, `su`, and creating host accounts are not
used. Instead, the environment uses the pre-existing unprivileged user
namespace mechanism:

- `/etc/subuid` and `/etc/subgid` already contain a 65536-ID subordinate range for the local user (not
  modified by this work). The layout needs 4 subordinate UIDs and 6
  subordinate GIDs.
- The invoking process forks a child, the child calls
  `unshare(CLONE_NEWUSER)`, and the parent runs `newuidmap` and `newgidmap`
  to write only that child's `uid_map` and `gid_map`:
  UID map `0 -> 1000` (bootstrap), `1 -> 100000`, `2 -> 100001`,
  `3 -> 100002`, `4 -> 100003`; GID map `0 -> 1000` (bootstrap),
  `1 -> 100000`, `2 -> 100001`, `3 -> 100002`, `4 -> 100003`,
  `5 -> 100004` (owner channel), `6 -> 100005` (agent channel).
- `/usr/bin/newuidmap` and `/usr/bin/newgidmap` are mode `0755` (no setuid
  bit) with file capabilities `cap_setuid=ep` and `cap_setgid=ep`. They can
  only map the caller's delegated subordinate IDs. No host root privilege is
  obtained; role processes drop to the inner UID/GID of their role and
  supplementary groups 5/6 as listed above, which are distinct outer host
  IDs with no capabilities in the parent namespace.
- The namespace bootstrap process (inner UID 0, outer host UID of the local user) is
  equivalent to a trusted host administrator/launcher, not one of the
  identities. It creates the layout, starts the test listener, forks role
  probes, and removes the layout. It is not part of the role isolation
  boundary.
- All helper children set `PR_SET_PDEATHSIG=SIGKILL`; listeners use a control
  pipe and are stopped and reaped before cleanup.
- `run-role` and `serve` start each role in a PID namespace of its own, below a
  PID 1 that belongs to the launcher. When the role exits, or the wrapper exits or
  is killed with SIGKILL, the kernel ends every process of that namespace,
  detached ones included. `/proc` remains the host's, so roles see the process list
  as they would on a host.
- A role starts in `/` with stdin, stdout and stderr only; every other descriptor
  of the launcher is closed on exec. `NoNewPrivs` is set to 1. The capability
  bounding set stays full, but the role holds no capability.

`preflight` alone decides whether the host can do this. It looks for a delegated
subuid/subgid range of the required size, for `newuidmap` and `newgidmap`, and at
the namespace settings. It then has a child create a user and a PID namespace,
because a security module, a seccomp filter or a used-up limit can refuse them
although tools and settings look fine. That attempt runs no mapping tool.

| Outcome of `verify-separation --mode userns` | `status` | Exit code |
| --- | --- | --- |
| Every required check ran and passed | `verified` | 0 |
| Any problem after preflight, including a failing `newuidmap` or `newgidmap` | `failed` | 1 |
| Preflight finds the host lacking; nothing is created | `unverified`, with a reason | 2 |

The other commands treat the same cases alike: 2 if preflight finds the host
lacking, 1 for a later failure. `run-role` and `serve` otherwise return the status
of the role, which can also be 1 or 2. A mapping tool that is installed but lacks
its file capabilities passes preflight and is therefore a failure. Same-UID
simulation never substitutes for identity separation.

A layout that could not be set up is removed, also with `--keep`, by
`verify-separation` and `prepare`. Parent directories created for it stay. A failed
`bootstrap` leaves the layout; remove it with `destroy`.

## Commands and startup

Run from the repository root. All runtime data must be outside the repository;
the examples use `/tmp`.

Preflight and verification:

```sh
python3.11 -m isolation preflight
python3.11 -m isolation verify-separation --mode userns
python3.11 -m unittest tests.test_isolation_env -v
```

`verify-separation` creates a temporary layout under `/tmp`, starts a
test-only fake listener as core, runs real permission probes as core, owner,
agent-a, and agent-b, and removes the layout unless `--keep` is given.
`--root <new-path>` selects a new path; the path must not already exist. It
reports `verified` only if every check in `REQUIRED_LAYOUT_CHECKS` and
`REQUIRED_PROBES` ran exactly once, with the required expectation, and passed.
Both lists are literals, separate from the values the layout is built from. For
each layout check they pin type, owner, group and mode, for the identities the
UIDs, GIDs and supplementary groups, and for each probe the answer. Both the
expectation a check recorded and what it found are compared with them, so
weakening the layout and its check together gives `failed`. A probe counts as
denied only with `EACCES`.

Single-user development layout:

```sh
ROOT="/tmp/hearth-isolation-single-$USER"
python3.11 -m isolation prepare --mode single-user --root "$ROOT"
python3.11 -m isolation verify-separation --mode single-user --root "$ROOT"
# The command above exits 2 with status "unverified" and isolation
# "not isolated (shared UID)"; same UID is not isolation.
python3.11 -m isolation destroy --root "$ROOT"
```

Persistent separated layout:

```sh
ROOT="/tmp/hearth-isolation-$USER"
python3.11 -m isolation prepare --mode userns --root "$ROOT"
python3.11 -m isolation show-env --root "$ROOT" --role agent-a
python3.11 -m isolation show-env --root "$ROOT" --role agent-b
python3.11 -m isolation destroy --root "$ROOT"
```

The root path's existing ancestors must be searchable by other users
(other-execute), because mapped role UIDs are "other" on the host filesystem.
Under a user's home directory with mode `0700`, use a path under `/tmp` instead. The
JSON manifest (`<root>/isolation.json`) records the exact paths, modes, inner
and outer role IDs, primary groups, channel groups, and creates no secret
files beyond the synthetic fixture tokens (which are clearly marked synthetic
and are not real Hearth credentials).

`run-role` accepts `--role core`, `--role owner`, `--role agent-a`, or
`--role agent-b` (the legacy `--role agent` is an alias for `agent-a`, and
`--agent-name` remains accepted for the old CLI shape). It executes an
arbitrary command with the selected identity's UID/GID/groups and environment,
and forwards stdin, stdout, stderr, and the exact exit status unchanged in the
separated namespace mode. This was tested with raw binary stdin including NUL
and non-UTF-8 bytes, exact stdout/stderr bytes, and exit code 42 for all
identities.

Running the real Hearth processes. Use an interpreter that has the runtime
dependencies (`mcp`, `jsonschema`):

```sh
ROOT="/tmp/hearth-isolation-$USER"
python -m isolation prepare --mode userns --root "$ROOT"
python -m isolation bootstrap --root "$ROOT"   # program copy, database, owner
python -m isolation serve --root "$ROOT"       # foreground; stop with SIGTERM

# In another terminal:
as() { role=$1; shift; python -m isolation run-role --root "$ROOT" --role "$role" -- "$@"; }
as owner "$ROOT/app/bin/hearth-owner" agent-add --name a --provider none \
  --uid 3 --credential-out "$ROOT/owner/a.handoff"   # inner uid of agent-a
python -m isolation hand-over --root "$ROOT" --name a.handoff --agent agent-a
as agent-a "$ROOT/app/bin/hearth-mcp"          # MCP over stdio
```

With `--provider none` this agent can connect but gets no content. To share something with it, register a
provider and approve both `read` and `disclose`, see [MCP](MCP.md).

Environment variables set by `run-role`:

- core: `HEARTH_ISOLATION_ROOT`, `HEARTH_ISOLATION_ROLE`,
  `HEARTH_ISOLATION_MODE`, `HEARTH_DATA_DIR`, `HEARTH_RUNTIME_DIR`;
- owner: the common variables plus `HEARTH_CORE_UID`, `HEARTH_OWNER_SOCKET` and
  `HEARTH_OWNER_CREDENTIAL_FILE`;
- agent-a: the common variables plus `HEARTH_CORE_UID`, `HEARTH_AGENT_SOCKET` and
  `HEARTH_AGENT_CREDENTIAL_FILE=<root>/agents/agent-a/credential`;
- agent-b: the common variables plus `HEARTH_CORE_UID`, `HEARTH_AGENT_SOCKET` and
  `HEARTH_AGENT_CREDENTIAL_FILE=<root>/agents/agent-b/credential`.

From the launcher's own environment only `PATH`, `LANG`, `LC_ALL`, `PYTHONUTF8`
and `TERM` are passed on. SIGTERM and SIGINT are forwarded to the role.

`destroy` waits up to 5 seconds for running roles and then refuses. It also
refuses a directory whose manifest names another root, as do all other commands.
In a single-user layout, the launcher does not end what a role leaves behind, and
`destroy` notices only roles whose wrapper is still running.

Each `run-role` invocation creates a fresh user namespace mapping the same
outer subordinate IDs, so separate invocations have the same host-side file
ownership and socket-group permissions. Role commands (and any virtualenv
containing them) must be readable/executable by the mapped outer UIDs
(100000..100003 for identities), and all ancestor directories of the
executable must be other-executable.

The database and credentials created by `prepare` are permission fixtures.
`bootstrap` removes them, and refuses if the database is not the fixture.

## Real processes

**Program copy.** `bootstrap` copies `src/hearth` and its installed runtime
dependencies to `<root>/app`, owned by the supervisor and writable by no role.
Home directory permissions stay as they are. The launchers run the system
interpreter with `-I`, so environment variables cannot inject modules.

**Credentials.** `hearth-core init` runs offline as `core`, under the core's
lock, and writes the owner credential to a private file. The supervisor changes
its owner and renames it into the owner's directory, so no copy remains. Agent
credentials are issued to the owner's directory through the owner socket, then
moved to one agent by `hand-over` in the same way. No credential is printed,
logged or passed in argv.

**Configuration.** `serve` starts the core in separated mode, with the allowed peer
uids and the group of each channel. The owner registers each agent's uid with
`agent-add --uid` or `agent-bind`. These are the inner uids (3 and 4), because the
core runs in the namespace; they mean something else on the host. `serve` also names the ancestors of the root that belong to the host's
root (`--unmapped-ancestor`), after checking them outside the namespace.

**Life cycle.** `serve` waits for the ready line (`--ready-timeout`, 20 s), fails
if the core exits first, forwards SIGTERM and returns the core's exit status. If
the wrapper is killed, the core ends too.

**Verified** by `tests/test_isolation_real.py` with real handshakes of both agents:

| Check | Result |
| --- | --- |
| Seven-step acceptance with the four uids, including a core restart | passes |
| Each agent: database, data directory, core lock, owner credential, the other agent's credential, `owner.sock` | refused by the kernel |
| Each agent: `/proc/<core>/fd`, `environ`, `mem`, ptrace, signals | refused by the kernel |
| Each agent: replace the socket, its directory, the program or the interpreter | refused by the kernel |
| Agent A: read, trace or end agent B's running `hearth-mcp` | refused by the kernel |
| The same attempts by the user they are meant for: `core`, owner, the other agent, or the supervisor for the program and manifest | allowed (control; the interpreter has none) |
| Wrong credential, the other agent's credential, the owner's credential on `agent.sock`, a uid that is not allowed | refused by the core, all alike |
| Each agent's own credential, also as a copy | accepted (control) |
| Another uid registered, or the registration removed, during a live session | refused at the next request |
| Markdown import, export and import by descriptor, from a directory the core cannot enter | passes |

Process probes run inside the target's own user namespace and the host's PID
namespace, with the uid, gid and supplementary groups of the role. Every `run-role`
has namespaces of its own. Between those the kernel refuses tracing even for equal
uids, and other roles have no PID at all, which would prove nothing about uids.

The real tests are skipped, as unverified, only if the host lacks the mapping
tools or the subordinate IDs, or refuses the namespaces. `tests/namespaces.py` asks
the host for the same things as `preflight`, but without using `isolation/`. A failed `prepare` or `bootstrap`
fails them.

## Verified on the development host (2026-12-30)

This records the four identities of Phase 1.5. The run with six identities on the same
day was also `verified`: 24 layout checks, and every required probe of all six roles.
Its required IDs are 8 UIDs and 10 GIDs, and the identity check is now named
`six_distinct_identities_and_separate_channel_groups`.

Commands and results of the layout checks, as recorded before the real processes
were integrated. For those, see the section above.

1. `python3.11 -m isolation preflight` (exit 0): `uid=1000`, `gid=1000`,
   local login user; `subuid` and `subgid` both `start=100000, count=65536`;
   `required_uid_ids=4`, `required_gid_ids=6`;
   `newuidmap=/usr/bin/newuidmap`, `newgidmap=/usr/bin/newgidmap`;
   sufficient `max_user_namespaces`; `userns_prerequisites_ready=true`.

2. `python3.11 -m isolation verify-separation --mode userns` (exit 0):
   `status: "verified"`, 16 layout checks plus 52 probe checks
   (agent-a 16, agent-b 16, core 8, owner 12), all `ok: true`;
   `failed_checks: []`; `cleanup: {"removed": true}`; fake listener stopped
   cleanly. The result explicitly records:

   - `scope.layout_and_connection_probes: "verified"`
   - `scope.real_handshake_authentication: "unverified (test-only fake
     listener; no real core or client)"`
   - `fake_listener.note: "test-only AF_UNIX accept loop as the core role;
     not Hearth core; does not implement handshake or IPC protocol"`

   Mapping recorded:

   ```text
   inner roles: core=1, owner=2, agent-a=3, agent-b=4
   inner primary GIDs: core=1, owner=2, agent-a=3, agent-b=4
   outer UIDs:  core=100000, owner=100001, agent-a=100002, agent-b=100003
   outer GIDs:  core=100000, owner=100001, agent-a=100002, agent-b=100003
   channel groups: owner gid=5 outer=100004; agent gid=6 outer=100005
   supplementary groups: core [5, 6], owner [5], agent-a [6], agent-b [6]
   ```

   Key permission results from that run (all denials are kernel
   `EACCES`, errno 13):

   | Probe | Result |
   | --- | --- |
   | agent-a reads own credential | allowed |
   | agent-a reads agent-b credential | denied, errno 13 |
   | agent-a lists agent-b directory | denied, errno 13 |
   | agent-a reads database / lists data directory | denied, errno 13 |
   | agent-a reads owner credential / lists owner directory | denied, errno 13 |
   | agent-a connects agent.sock (positive control) | allowed |
   | agent-a connects owner.sock | denied, errno 13 |
   | agent-a creates/renames under agents root | denied, errno 13 |
   | agent-a writes own directory | allowed |
   | agent-b reads own credential | allowed |
   | agent-b reads agent-a credential / lists agent-a directory | denied, errno 13 |
   | agent-b reads database / data directory / owner credential | denied, errno 13 |
   | agent-b connects agent.sock (positive control) | allowed |
   | agent-b connects owner.sock | denied, errno 13 |
   | agent-b creates/renames under agents root | denied, errno 13 |
   | agent-b writes own directory | allowed |
   | owner reads own credential / connects owner.sock | allowed |
   | owner connects agent.sock | denied, errno 13 |
   | owner reads database / lists data directory | denied, errno 13 |
   | owner reads agent-a/agent-b credentials, lists both agent directories | denied, errno 13 |
   | core reads database / writes data directory | allowed |
   | core reads owner credential | denied, errno 13 |
   | core reads agent-a and agent-b credentials | denied, errno 13 |

   All 16 layout checks matched the exact owners, groups, modes, and file
   types in the table above: the 15 path checks plus the
   `four_distinct_identities_and_separate_channel_groups` check. The fake
   listener only ran an `AF_UNIX` accept loop as the core role; it did not
   read credentials, perform a handshake, or implement any IPC method. These
   results are layout and connection probes, not authentication results.

3. `python3.11 -m unittest tests.test_isolation_env -v` (exit 0): 5 tests
   passed in about 1.0s:
   `test_preflight_reports_host_facts`;
   `test_run_role_preserves_stdio_and_exit_code_for_all_identities`;
   `test_single_user_layout_modes_and_unverified_separation`;
   `test_userns_prepare_run_role_cross_namespace_permissions` (covers
   agent-a/agent-b/owner/core identities, credentials, directories, sockets,
   environment, and permissions across separate user namespaces);
   and `test_userns_verify_separation_is_verified_or_explicitly_unverified`.

4. `python3.11 -m isolation verify-separation --mode single-user --root ...`
   (exit 2): `status: "unverified"`, `isolation: "not isolated (shared UID)"`,
   `fake_listener: "not run"`, with the reason that the shared-UID layout runs
   all four identities under the same OS UID and must never be counted as
   passing identity separation.

5. `python3.11 -m isolation verify-separation --mode userns --root <path>
   --keep` followed by `destroy --root <path>`: the layout remained on disk
   after `--keep` and `destroy` returned `{"status": "removed"}`; no leftover
   processes or verification roots were observed.

6. `python3.11 -m py_compile isolation/*.py tests/test_isolation_env.py`:
   passed.

## Explicitly unverified / not claimed

- **Actual agent products:** not verified. The MCP sessions come from the test
  client, not from a real agent program with its own tools and privileges.
- **Real host OS accounts:** not verified. No host accounts were created and
  no `sudo`/`su`/user provisioning was used; there is only one normal login user
  on this host. The verification above uses the contract's permitted
  equivalent isolated namespace, not provisioned host accounts. A production
  separated deployment still requires an administrator to create core, owner,
  agent-a, and agent-b accounts and the owner/agent channel groups, plus a
  separate real-host-account verification run. Its service manager must limit
  descriptors, new privileges and process trees as the launcher does here, and the
  owner must register the uids of those accounts.
- **More than two agents and shared-agent-UID mode:** only `agent-a` and
  `agent-b` with independent UIDs/GIDs are provisioned and tested. A shared
  UID mode is explicitly not isolation and is reported as `unverified` with
  `isolation: "not isolated (shared UID)"`; it was not counted as passing.
  Additional agents, dynamic agent provisioning, and the contract's possible
  shared-agent-UID deployment are not tested.
- **Namespace bootstrap and host admin:** the inner UID 0 supervisor maps the
  invoking host user and can bypass role permissions inside the layout, just
  as a host administrator/root can. Host-level compromise and same-UID
  attackers are outside this isolation boundary.
- **File/permission races and resource limits:** not tested. The checks verify
  static ownership/modes and kernel access decisions at one point in time.
- **No TCP listeners:** the environment only creates `AF_UNIX` sockets and
  runs no network servers; no port-scan tool is installed, and no TCP
  listener code exists in this environment.

## Settled integration questions

- The core accepts this layout, creates both sockets itself and assigns their
  groups through its supplementary groups, without setgid directories.
- The variable names are `HEARTH_AGENT_SOCKET`, `HEARTH_AGENT_CREDENTIAL_FILE`,
  `HEARTH_OWNER_SOCKET`, `HEARTH_OWNER_CREDENTIAL_FILE` and `HEARTH_CORE_UID`.
- The mode, the allowed peer uids and the channel groups are start-up flags of the
  core. The uid of each agent is registered by the owner.
- `prepare` needs an explicit mode and never falls back to single-user.
- Isolation needs one uid per agent. Agents sharing a uid are one trust domain.

## Reproducing and cleaning up

All verification commands are safe to rerun; each creates a fresh root under
`/tmp` and removes it on exit (unless `--keep` is passed for
`verify-separation`). If a `--keep` layout is left behind, remove it with:

```sh
python3.11 -m isolation destroy --root "<root>"
```

No host files outside the chosen run root are modified, no system packages are
installed, no network listeners are opened, and no real data is read.
