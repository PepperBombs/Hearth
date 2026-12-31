# Core IPC contract · version 1

2026-12-30 · Interface specification. For what is implemented and verified see [architecture](ARCHITECTURE.md) and [security boundaries](SECURITY.md); for the trade-offs see [decision 011](DECISIONS.md). Frames and message types are in `src/hearth/protocol.py`, methods and argument schemas in `src/hearth/methods.py`.

## Processes

There is only one core process, and only it opens SQLite. The MCP stdio process and the owner command are thin clients, without a mode that opens the database directly and without a fallback. Identity binding, authorization, audit and the delivery gate all run in the core. Clients cache no content.

## Sockets

Two Unix stream sockets are in separate directories, `<runtime>/agent/agent.sock` and `<runtime>/owner/owner.sock`, both outside the data directory. Nothing listens on TCP.

| Deployment | Directory | Socket |
| --- | --- | --- |
| Single-user development | 0700 | 0600 |
| Separated deployment | 0750 or 0710, with the group of that channel | 0660, owned by the core, with the same group as the directory |

Connecting to a Unix socket needs write permission on the socket file, so a separated deployment needs 0660. In no case do other users have access. A socket is created as 0600 under a strict umask within a directory that is already restricted; it is never opened first and tightened later. In a separated deployment the group is set first, and 0660 allowed only then; it does not rely on a setgid directory. In a separated deployment the core, the owner and each agent use different system users. At startup the core checks the owner and mode of the directories and refuses to start if they are unsafe. Other users must not be able to write to the parent directories of the data and runtime directories either, except for sticky directories owned by root (such as `/tmp`). Within a user namespace, the host's root appears as the overflow uid and cannot be told apart from other unmapped users. The core therefore refuses by default, and accepts only parent directories that whoever starts it has checked outside the namespace and listed one by one with `--unmapped-ancestor`.

## Frames

A 4-byte unsigned big-endian length, followed by one UTF-8 JSON object, at most 1 MiB. An oversized, malformed or late frame closes only that connection. Duplicate keys, `NaN` and anything that is not an object count as malformed.

The number of connections, the handshake time and the request time are all limited. The defaults are:

| Item | Value |
| --- | --- |
| Connections | Agents 32; per agent identity 8; agent connections per uid that have not completed the handshake 8; owner 8 |
| Completing the handshake | 5 seconds |
| Receiving a whole frame, from its first byte | 5 seconds |
| Waiting for the serial gate | 15 seconds, after which `unavailable` is returned |
| Writing out a response | Agent 1 second, owner 10 seconds, after which the connection is closed |

## Handshake

The first frame is `{"protocol": 1, "credential": "..."}`. The socket determines the channel; the client cannot declare it. On success the connection is bound to one identity, and the response is `{"id": "", "ok": true, "result": {"protocol": 1}}`. On failure, an error whose `id` is an empty string is returned and the connection is closed.

Later frames carry no identity, and any identity field leads to refusal. Every request checks the credential, the agent's state and the grants again. The core gets the peer uid with `SO_PEERCRED`, a value the kernel recorded when the connection was made and the client cannot declare. It is only an additional check and cannot replace the credential. Connections whose uid is not in the allowlist of that channel are always refused.

### Binding agents to uids

The mode is given explicitly with `hearth-core serve --mode`. It has no default, and clients cannot choose it.

| Mode | Behavior |
| --- | --- |
| `single-user` | Accepts only the same uid as the core; refuses to start if other uids are given. Does not check bindings and **provides no isolation between agents** |
| `separated` | `--agent-uid` must be listed and must not equal the uid of the core or the owner, otherwise it refuses to start. Each agent can connect only from the uid that the owner registered for it |

The owner registers through the owner socket. An agent has only one uid and a uid belongs to only one agent, which database constraints guarantee. The methods are `agent_bind` and `agent_unbind`, and `agent_add` can carry a `uid`; the commands are `agent-bind`, `agent-unbind` and `agent-add --uid`. Disabling an agent also frees its uid.

Separated mode compares the peer uid with the registered value at the handshake and on every request. If it is not registered or does not match, the same `unauthenticated` is returned as for other failed sign-ins. Any change of the registration, including registering the same uid again, invalidates the open sessions of that agent at the next request or delivery check, and a new handshake is needed.

A uid is a number in the user namespace of the core process. In another namespace or on another host, the same number may be a different user. Bindings are therefore neither exported nor imported, and have to be registered again after a change of the runtime environment. `core_status` (`hearth-owner status`) gives the mode, whether it isolates agents, and the `uid_map` of the core.

### Which refusals are audited

| Case | Audit |
| --- | --- |
| The uid is not in the allowlist; the handshake is malformed or times out | Yes, with the peer uid and a reason code |
| The credential is unknown, revoked or used on the wrong channel; the agent is disabled; the uid is not registered or does not match | Yes, as above |
| More than 8 connections of the same agent identity | Yes; the identity is proven at this point |
| Malformed frames, or methods, arguments or descriptors that are not allowed, after the handshake | Yes |
| The channel is full, or the uid already has 8 connections that have not completed the handshake | **No**, closed directly |
| The peer disconnects before completing the handshake; the core cannot accept a connection or create a thread | **No** |
| The database is unavailable, or waiting for the gate times out | Cannot be written; the request is refused |

Connections refused for lack of capacity are deliberately not audited. Writing to the database for each refusal would let an unauthenticated party flood the audit log and occupy the write lock again and again.

The `peer_uid` column is the peer uid given by the kernel. In separated mode, a caller that has not proven its identity is recorded as `unknown`, and the principal the credential belongs to is recorded only in `claimed_actor_id`, not as the actor. Credentials are never written.

Clients also check the peer uid before sending a credential. If it is not the user of the core, they close the connection and report `unavailable`; at startup `hearth-mcp` also says whether `HEARTH_CORE_UID` does not match or is not set. By default it must equal the client's own uid; a separated deployment gives the uid of the core with `HEARTH_CORE_UID`.

## Requests and responses

```text
{"id": "...", "method": "...", "params": {...}}
{"id": "...", "ok": true, "result": {...}}
{"id": "...", "ok": false, "error": {"code": "...", "message": "...", "request_id": "..."}}
```

`id` is 1 to 64 letters, digits, `_` or `-`. A connection has only one request at a time. Each socket has an explicit allowlist of methods. The agent socket has 8 operations: read, search, list, disclose, two kinds of proposal, access request, and its own registration. The direct writes that were removed get the fixed reply `propose_instead`. Error codes keep their existing meaning and do not reveal whether an object exists. Two are added: `outcome_unknown` is produced by the client, and `invalid_bundle` occurs only on the owner channel, with a fixed reason code in the message.

The owner's list methods return pages, `{"items": [...], "next": <cursor or null>}`, so that a result does not exceed one frame. The owner command fetches all pages automatically. Each page is a separate transaction, so with changes in between, the results may not belong to the same moment.

## Delivery and withdrawal

The delivery check, committing the audit record and writing out the response to the agent are completed while holding the serial gate once. A withdrawal has to enter that gate too, so after it returns, content under the old grant is no longer written out. Requests of the owner go before queued agent requests, and a withdrawal waits at most for one request in progress and its limit for writing out.

## Disconnection

The client reports `unavailable`. If sending a write request had begun and the response was lost, it reports `outcome_unknown` and does not retry automatically. Reading needs a new connection and a new handshake.

The core may also still be there but not answer. For this the client opens another connection and immediately closes its writing direction; a running core reads the end and hangs up. This needs no credential and writes no audit record. If the uid is not in the allowlist, the core already refuses and audits on this connection, and the client takes over this reply directly without connecting a second time. The client asks once before each request is sent, and again every 3 seconds while waiting for the reply. If the core does not hang up, the client gives up: with `unavailable` if the request was not sent yet, and with `outcome_unknown` for a write request already sent. The connection is then closed at once, so a late reply is not taken for the reply to the next request. Several threads of one client take turns on one connection, and the order of the turns is not guaranteed. As soon as the core is found not to be running, all requests that were already waiting for their turn get `unavailable` immediately and do not have to wait for it. A core that runs but is busy still has its full time: 20 seconds for the handshake and 60 seconds for a request. The limits of the gateway and Ember are shorter, see [decision 026](DECISIONS.md).

## Files

The core does not open paths given by a client. The owner command opens the file or directory and passes the descriptor with the request frame, using `SCM_RIGHTS`.

- A method that needs a file accepts exactly one descriptor; none or several are refused. Other methods refuse when they receive a descriptor. The agent socket refuses all descriptors, and a handshake frame cannot carry any either.
- Descriptors are received as close-on-exec. Every refusal closes all descriptors received, also when the ancillary data was truncated. The RPC layer of the core closes its own copy after success and after an error.
- The core checks the type with `fstat`: a scan needs a directory, reading and writing bundles needs a regular file. FIFOs, sockets and devices are refused.
- The owner command opens the scan root level by level, and a link at any level is refused. The core then checks that the current path of the descriptor equals the path the owner approved.
- For an export, the owner command creates a temporary 0600 file and passes it in, and publishes it only on success, without overwriting.

The adapter entry points do not close the descriptors passed in:

```python
markdown.scan_fd(root_fd: int) -> Iterator[MarkdownRecord | ScanIssue]
portable.read_bundle_fd(fd: int) -> PortableSnapshot
portable.write_bundle_fd(snapshot: PortableSnapshot, fd: int) -> None
```

## Startup

`hearth-core serve --mode <single-user|separated> --data-dir <data> --runtime-dir <runtime>` runs in the foreground and stops normally on SIGTERM. Only when both sockets are listening does it write the one line `hearth-core: ready` to stderr.

A separated deployment gives the groups of the channels with `--agent-gid` and `--owner-gid`, and the permitted peer uids with `--agent-uid` and `--owner-uid`, which can be repeated. By default the owner channel allows only the core's own uid. These can be configured only when starting the core, and the directories must then have been created beforehand.

`hearth-mcp` accepts only `HEARTH_AGENT_SOCKET` and `hearth-owner` only `HEARTH_OWNER_SOCKET`. Both can be given the uid of the core with `HEARTH_CORE_UID`. How credentials are entered has not changed, and neither accepts a data directory. If `hearth-mcp` cannot start, it writes one line with the reason to stderr and answers the client's first request with the same reason, see [MCP](MCP.md#if-it-does-not-work). Initialization and migration run only in the core, or in offline administration commands that need the same lock.
