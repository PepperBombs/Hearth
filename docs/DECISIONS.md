# Decision record

2026-12-30 · Each entry states its own status. When an adopted entry changes, the reason, the alternatives, the effects and the verification results are appended.

## 001 Settled · Product boundaries

Individuals own their data. Local first, self-hosted, open interfaces, portable. Chat plus Spaces created by the user. Hearth holds identity, authorization and data; Ember, specialist agents, models and memory engines can be replaced. The user has the final say on disclosure. The direct consequence is that approval and audit must work independently of any model.

## 002 Measured · Snapshot of the development environment

Local verification ran on Linux ARM64 (4 cores, about 22 GiB of memory), with Python 3.11 and the FTS5 of SQLite 3.34 for availability probes. node:sqlite of Node 22 can create FTS5 tables too. The Go toolchain was not installed, so nothing was compiled or measured with it. This is only a snapshot of the environment: container quotas and the performance of other devices were not established, and it is neither a minimum configuration nor a performance ranking.

With the default FTS5 of Python 3.11, a full-text match of the whole of one Chinese record (ten characters, “the project decided to use local storage”) had 1 hit, and a search for the two characters in it that mean “decide” had 0 hits. The candidate solution is to restrict the accessible set first and then match substrings, and to test Chinese word segmentation and incremental index updates later. These are only availability checks, without any ranking of throughput, memory or languages.

## 003 Proposed · Default candidates for Phase 1

Try a modular monolith in Python 3.11 + SQLite with a local MCP adapter first. Start with a single write transaction to keep authorization, audit and versions consistent, and to reduce external services and installation effort. FTS5 serves as an acceleration layer that can be rebuilt. Vector databases, a resident inference service and A2A are put off. See [architecture](ARCHITECTURE.md) and [research](RESEARCH.md).

The technology stack is not settled yet. Before the first slice, check the supported runtimes, the MCP SDK version, the licenses and the maintenance of SQLite. If distribution becomes the bottleneck, compare Go first. If sharing contracts with the front end brings clear benefits, then compare TypeScript. Using one set of synthetic Chinese and English records, concurrent withdrawal and crash-restart scenarios, compare the installation steps, cold start, peak memory, search P95 and correctness of permissions on ARM64 and x86-64. If queuing on the single writer affects interaction, evaluate a separate database.

## 004 Open · Release and trust

The open-source license, the minimum target hardware, owner authentication and recovery, the method of isolation, backup keys and deletion periods still have to be decided. Visuals and interaction will be checked once the prototype has been received. Development stays local until there is explicit authorization.

## 005 Settled · Data adapters that handle files only, and portable bundles

The Markdown scan and the portable bundles are implemented by `hearth.adapters`, which touches neither the database nor permissions. A bundle is a ZIP with `manifest.json` and one JSONL per table, and records versions, line counts, byte counts and SHA-256. Writing is atomic, with mode 0600, and refuses to overwrite; reading returns only after everything has been verified. The manifest has no signature. It reveals only corruption and changes whose digests were not recalculated, and cannot detect someone who rewrote all the digests.

Phase 1 refuses every symbolic link below the root directory, including links that point inside the root, and records each one as a ScanIssue. The cost is that users who organize notes with links have to use real files instead. Re-evaluate when there is a real need of this kind. For the format see [data adapters](DATA_ADAPTERS.md).

## 006 Adopted · Phase 1 technology stack and rollback-journal mode

Confirms the modular monolith in Python 3.11 + SQLite of 003. The only runtime dependencies are the official MCP SDK (tested with 2.4.1, MIT, requires Python 3.11+) and jsonschema. The use of the SDK was checked against its README, its migration guide and the installed source. The low-level `Server` is used and Hearth validates arguments itself, so that error messages of the framework do not echo data. The constraint is `mcp>=2.4.1,<3`; there is no lock file.

WAL is not used. According to the [official SQLite documentation](https://sqlite.org/wal.html), WAL mode in 3.7.0 to 3.51.2 has a rare corruption bug with several connections, while the verification environment has 3.34.1 and several processes share one database. The DELETE journal, `synchronous=FULL` and `secure_delete=ON` are used instead. The cost is that reads and writes wait for each other, for at most 5 seconds, before unavailable is returned. In this version every read writes an audit record, so it needs the write lock anyway. Re-evaluate when the runtime SQLite has reached a fixed version and queuing affects interaction. The performance comparison of ARM64 and x86-64 listed in 003 has not been done yet.

The migration files are in `src/hearth/migrations/`, so that they are installed with the package.

## 007 Adopted · Chinese search by exact substring scan within the authorized set

The default FTS5 does not segment Chinese, and trigram cannot match words shorter than three characters. Phase 1 builds no full-text index. It first works out which versions and fields are currently allowed, then matches substrings in those texts after NFKC normalization and case folding. All words separated by spaces have to match; title matches come first, then the order is by time and identifier. Queries of one and two characters have tests. There are no global term frequencies and no index, and so none of the leaks and rebuilding problems that come with them.

The cost is that the time grows linearly with the authorized set, and that matches can cross word boundaries (`\u4eac\u4e1c`, the name of a company, matches inside `\u5317\u4eac\u4e1c\u8def`, “Beijing East Road”). Simplified and traditional forms and synonyms are not handled. Scale and latency were not measured. When the authorized set reaches several thousand items or latency affects use, evaluate an index partitioned by principal.

## 008 Adopted · Semantics of read and disclosure grants

- A `read` grant only lets the agent itself receive fields; the recipient is always that agent. A `disclose` grant is for each party other than the agent. The model provider behind an agent is one of the recipients, so an agent connected to a model provider also needs a `disclose` grant for that provider before it can read content. If the provider is unknown, everything is refused. `none` is a declaration by the owner, which Hearth cannot verify.
- A grant is bound to the agent, the version of the object, the scope, the fields, the purpose, the action, the recipient, and the start and end time. Writing something does not imply permission to read it either. Only authorized fields are matched, because otherwise queries could probe the other fields.
- A purpose has to be registered by the owner first. For one that is not registered, only a reason code is recorded, so that free text does not get into the audit log. The agent states its purpose itself, and it cannot be proven.
- Besides the five status words there is `unverified_import`, because imported content is neither a claim by an agent nor an inference. A new version from an agent does not replace a version the user has confirmed; the two exist side by side. An agent does not see “superseded”, so that it does not learn of a new version it is not authorized for.
- The first fetch and the delivery are two steps. At delivery, the grant, its validity and the authorization generation are checked again under the write lock. Any change of the generation leads to refusal, so a normal request occasionally has to be retried once.

The alternative is to understand `read` as permission to search only, and to count every delivery as disclosure. Then every sharing would need two approvals, and permission to read alone would be almost useless. Re-evaluate once there are real workflows.

Decided to keep this entry: writing a memory does not give the writer permission to read it. An agent needs the owner's approval to read what it wrote itself as well.

Tightened from Phase 3 on by [029](#029-adopted--mcp-clients-as-external-recipients-writes-become-proposals-awaiting-review): neither `none` nor `unknown` gets content any more, every agent needs a `disclose` grant for its model provider, and agents no longer write memories directly.

## 009 Adopted · An import brings no permissions

The core keeps an allowlist of tables and columns for each format version, shared by building and applying snapshots. An unknown version, table or column is refused as a whole. Credentials, owners, write scopes, purposes, model providers, source directories, access requests and the audit log are not exported. An import is completed in one transaction: agents are disabled and have no credentials, grants are always `imported_inactive` with an empty approval time, user confirmation falls back to `unverified_import`, agents cannot continue writing to imported memories, and deletion records take precedence over imported rows.

If the same identifier has different content, or a deletion record in the bundle points to data that still exists locally, the whole import is refused and the owner has to deal with it first. The cost is that there is no item-by-item merge. Re-evaluate when building sync between several devices.

## 010 Settled · Opening the database directly is limited to verification with synthetic data

Decision: the stdio process opening the database directly is a temporary deviation from “accesses the core through restricted IPC” in the [architecture](ARCHITECTURE.md), accepted only for verification with synthetic data. The reason is that the correctness of authorization, withdrawal and audit can be verified first in this way, without introducing service management at the same time. The cost is that an agent with the same privileges can bypass all interfaces; see [security boundaries](SECURITY.md).

Before any real data is connected, every one of the following is required:

1. A separate core process that has the database to itself. **Implemented**, see 011.
2. The bridge on the agent side accesses the core only through restricted IPC. **Implemented**, see 011.
3. Isolation by operating-system permissions: agents and the core use different accounts, and the agents' accounts can read neither the database nor the owner credential. **Verified only within a user namespace**; not verified with real host accounts.
4. A test that has actually passed, run under the agent's account, proving that it can neither read the database directly nor obtain the owner credential. **Passed only within a user namespace**, see `tests/test_isolation_real.py`.

What was verified: in an unprivileged user namespace on this machine, with synthetic data, the real core, the owner command and two MCP bridges ran under four different uids. The system refused the agents' attempts to read the database and the credentials of others, and to inspect, terminate or replace the core.

Real host accounts and actual agent products are still not verified. An agent that can use sudo or runs as the outer account can still bypass this, because that account owns the mapping of the namespace. **Connecting real data therefore remains forbidden.** On hosts where the prerequisites are missing, the tests show as skipped, which counts as not verified.

Every agent needs its own uid. Several agents that share a uid are in the same trust domain and can read each other's credentials; that is not isolation.

The deviation of opening the database directly was removed in Phase 1.5. When preparing to connect real data, re-evaluate on the basis of the test results above; statements in documents cannot take their place.

## 011 Adopted · Local IPC contract between the core and its clients

Contract version 1 is agreed: two Unix sockets, one for agents and one for the owner, a length prefix followed by JSON, the channel determined by the socket, and files passed only as descriptors. The full text is in the [IPC contract](IPC.md). It uses only the standard library and adds no dependency. The alternatives are HTTP over Unix socket or gRPC; both would bring in dependencies and a larger parsing surface, while the need at present is only local, one question and one answer. Re-evaluate when streaming delivery or non-Python clients appear.

Details that the contract does not specify and the implementation settled:

- Withdrawal and delivery are coordinated by one serial gate within the process. The response to an agent is written while holding the gate, and the connection is dropped after more than 1 second. The cost is that only one request is handled at a time, and a slow agent briefly blocks other requests. SQLite allows only one write transaction anyway, and every read writes an audit record. Re-evaluate when concurrency makes the queuing noticeable.
- The owner's list results could exceed 1 MiB, so they are paged and the command fetches all pages automatically. When an import report has too many issues, only those that fit are listed and the rest are counted in `issues_omitted`.
- The data directory and the runtime directory each have a lock, so that two cores with different data do not delete each other's sockets.
- When importing Markdown, the core checks that the current path of the descriptor equals the approved path, to prevent a directory that was not approved from being passed in.
- Initialization became the offline command `hearth-core init`, because thin clients cannot create a database.
- Clients check the uid of the peer before sending a credential; separated deployments must set `HEARTH_CORE_UID`. The number of agent connections that have not completed the handshake is limited per uid.
- The host's root cannot be identified within a user namespace. Parent directories therefore have to be checked outside by whoever starts it and then named one by one; the overflow uid is not trusted across the board.

## 012 Experiment · Phase 1.5 unprivileged isolation verification environment

2026-12-30 · Status: experimental, synthetic-data verification only. The
environment documented in [ISOLATION_ENV.md](ISOLATION_ENV.md) implements the
Hearth 1.5 IPC contract v1 permission layout in `isolation/` and
`tests/test_isolation_env.py`. It runs `core`, `owner`, `agent-a`, and
`agent-b` as four distinct effective kernel UIDs and primary GIDs using an
unprivileged user namespace and the host's pre-existing delegated
`/etc/subuid` and `/etc/subgid` ranges (`newuidmap` and `newgidmap` file
capabilities, no sudo, no su, no setuid-bit binary, no host configuration
changes). Separate owner and agent channel groups (inner GIDs 5 and 6) grant
socket/directory access: `core` carries both channel groups as supplementary
groups, `owner` carries only the owner channel group, and `agent-a` and
`agent-b` each carry only the agent channel group, never the other agent's
primary group or the owner channel group. Their private directories are `0700`
and credential files `0600`, owned by the agent's own UID/GID, not the shared
channel group.

On the development host, identity UIDs 1/2/3/4 inside the namespace map to
outer UIDs 100000/100001/100002/100003 and channel groups 5/6 map to outer
GIDs 100004/100005. Checks verified, with real kernel `EACCES` errno 13, that
`agent-a` and `agent-b` each read only their own credential, cannot read the
other's credential or enter the other's directory, cannot change entries in
the root-owned `agents/` directory, cannot read the database/data directory or
owner credential, and cannot connect `owner.sock`; each can connect the shared
`agent.sock` as a positive control. `core` and `owner` cannot read either
agent credential. Single-user/shared-UID mode is retained for development and
explicitly reports `unverified` with `not isolated (shared UID)` (exit code
2), never as passing separation.

The real core, owner command and both MCP agents also run in this layout, see
"Real processes" in the environment document. That covers real handshakes of
both agents, descriptor transfer, credential and database bootstrap, a core
restart and refused attacks on the core process.

Costs and limits: this depends on administrator-provisioned subordinate ID
ranges (at least 4 UIDs and 6 GIDs) and on enabled user namespaces. The outer
user owns the mapping and can bypass all of it. Real host accounts, actual agent
products and more than two agents remain unverified, and agents sharing a uid
are not isolated from each other. Re-evaluate when host accounts are
provisioned, or if `newuidmap`/`newgidmap` use is disallowed. This experiment
does not lift the ban on real data in decision 010.

The launcher gives each role a PID namespace of its own, so that everything a
role starts ends with it, also when the wrapper is killed. It passes on three
descriptors only and sets `NoNewPrivs`. These are properties of this launcher. A
host deployment needs the same from its service manager.

## 013 Adopted · Binding agents to system uids

Decision: in separated mode, the owner registers exactly one uid for each agent, and a uid belongs to only one agent. The reason is that an independent cross-check found that, when only an allowlist of uids is checked, any permitted uid can use the credential of another agent, and the audit log then attributes the actions to the owner of that credential.

- The mode is a startup argument of the core, without a default. Startup is refused if another uid appears in single-user mode, or if separated mode is given no agent uid, or one that the core or the owner uses as well.
- Every registration creates a new `binding_id`, and a session remembers the value from its handshake. An old session therefore does not come back to life even if the uid is changed and then changed back.
- On a mismatch, the actor in the audit log is `unknown`, and the principal the credential belongs to is recorded separately as `claimed_actor_id`, so that the owner can notice a leaked credential.
- Migration 2 does not guess uids for existing agents. After the upgrade they are refused in separated mode until the owner registers them.
- Bindings are not put into portable bundles and not imported from them, because a uid has meaning only on this machine and in the namespace the core is in.

The cost is one more registration step for the owner, a new registration whenever a system user changes, and that several agents can no longer share one uid. The alternatives are to explain it only in the documents, or to record the uid without enforcing it; neither prevents the use of a stolen credential.

Verified only with synthetic data in an unprivileged user namespace, not with real host accounts. It does not change the ban on real data in decision 010. Re-evaluate when host accounts are connected, or when one agent needs several uids.

## 016 Adopted · A web session needs two secrets

The basis is a security review of the gateway. Browser cookies do not distinguish ports, and neither `SameSite=Strict` nor `HttpOnly` changes that. When the owner opens a page on another port of 127.0.0.1 in the same browser, that service receives Hearth's cookie and can replay it to the gateway from outside the browser. The original contract required only the cookie for reading, and `GET /session` returned the CSRF token, so someone replaying the cookie could read all memories and gain the ability to write.

- Signing in gives both a cookie and a tab token. The token appears only in the sign-in response. Except for signing in, every API request must carry both. The token is compared in constant time and is valid only for its own session.
- The front end stores the token in `sessionStorage`, which is isolated by port. A missing or wrong token is always 401 `unauthenticated`, so the front end needs only one rule: show the sign-in page.
- A new tab needs a new sign-in code and joins the same session after signing in. Signing out and expiry invalidate all tokens of that session.

The cost is one more sign-in for a new tab. The token can also be read by scripts of this page, so this relies on the CSP forbidding inline scripts and external sources. The alternatives are to list this only as a limitation in the documents, or to use only a token and no cookie. The first leaves a real vulnerability; the second has one less secret that scripts cannot read. Re-evaluate when several users, remote access or non-loopback addresses are needed.

## 017 Adopted · One supervisor process starts the demo, and each service has its own user

`./hearth-demo start` leaves one supervisor process, which starts the core, the gateway, Ember and the inference service in the isolation environment. The gateway runs as the owner, because it uses the owner channel. Ember and the inference service each have a new uid. The gateway and Ember share one group, and Ember and the inference service share another. Ember is the only user that can connect to the inference service.

- The supervisor holds a lock, and every service ends with its parent process, so even killing the supervisor leaves no processes behind. Stopping also confirms this with the layout lock.
- The core and the gateway are required; if one of them exits, everything stops. Ember and the model are not; if they fail, the rest continues and shows it truthfully.
- If there is no model, the command to install it is given. It is not downloaded automatically.
- The data stays outside the repository and is generated only once. The program and the front-end files are installed again at every start.

The cost is that there is no automatic restart and no start at boot, and that it works only with namespace isolation. The alternative is a systemd user service, which changes the configuration of the host and cannot provide different uids either. Re-evaluate when host accounts are connected or it runs for long periods.

## 018 Adopted · Behavior of the demo front end

For the local demo only.

- **“My Data” opens after signing in.** Decision 015 (a ruling on the prototype branch) defines the home page of the real product and remains valid; this entry does not change it. The demo shows the owner the data and grants first, because Spaces are not implemented yet.
- **Spaces are marked “Not yet”, and the page says that they are not available yet.** It shows no sample rooms, so that the prototype is not taken for a delivered feature.
- A write request that is cut off on the way is treated as `outcome_unknown`: the page says that it is not known whether it succeeded, asks the owner to read again, and **does not resend automatically**.
- A chat turn continues while the owner looks at other pages, and ends when the tab is closed or the owner signs out.
- Lists offer no sorting by name. The interface has only one order, newest first, and sorting just the pages read so far would be misleading.
- After a search, the text shown while waiting does not say whether anything was found. The service does not reveal the number of results before the answer is released; see 024.

The cost is that the home page of the demo differs from the real product, and that the owner has to look once more after an interrupted write request. Re-evaluate when Spaces are implemented or the real home page arrives.

## 020 Adopted · Local model and inference runtime

Ember uses the **Q4_K_M GGUF of Qwen3.5-4B**, run on the CPU by `llama-server` of **llama.cpp v1.2.0**. Neither needs an account or a token. The versions and SHA-256 values are pinned in `src/hearth/ember/setup.py`.

| Item | Source | License (the original text was read for the weights and the runtime) |
| --- | --- | --- |
| Weights, 3.03 GB | `ggml-org/Qwen3.5-4B-GGUF`, revision `8d43d974`, converted automatically from `Qwen/Qwen3.5-4B` by the llama.cpp organization | Apache-2.0, Copyright 2026 Alibaba Cloud |
| Runtime | Source of `ggml-org/llama.cpp`, commit `7b923e60` (v1.2.0, build 13368) | MIT, The ggml authors |
| Build tools | cmake 4.5.2 and ninja 1.13.2 from PyPI, hashes checked, deleted after the build | Apache-2.0 and BSD-3-Clause, Apache-2.0 (only the PyPI metadata was looked at) |

The official ARM binaries need glibc 2.38 and the development host has 2.34, so `setup` builds from the pinned source in user space, with the g++ or gcc-toolset already on the host. The build takes about 5 minutes and installs no system packages.

On 2026-12-30, one round for each on the local development host (4 cores), with seven synthetic questions, a system prompt of 460 tokens and one tool:

| Model | Prompt / generation (tokens per second) | Loading | Peak memory | Searched when it should | Observations |
| --- | --- | --- | --- | --- | --- |
| **Qwen3.5-4B** | 28 / 9.5 | 7–8 seconds | 4.3 GB | 6/6 | Says so truthfully when it finds nothing, marks what is unconfirmed, does not carry out instructions found in memories |
| Qwen3.5-2B (converted by unsloth) | 60 / 16 | 10 seconds | 2.9 GB (mapped) | 6/6 | One answer was not marked “unconfirmed” |
| Qwen3-1.7B | 53 / 17 | 14 seconds | 3.1 GB (mapped) | 3/6 | Says that it found nothing without searching; ruled out |
| Qwen3-4B (official GGUF) | 24 / 8 | 32 seconds | 6.2 GB (mapped) | 6/6 | Slower; one answer was not marked “unconfirmed” |

First token with the 4B: about 16 seconds from a cold start, about 2 seconds when the system prompt is cached, and about 2 to 3 seconds more once the search results are there. A complete answer with one search takes about 5 to 12 seconds. With memory mapping the 4B peaked at 6.6 GB, because the weights are rearranged for the CPU while a mapping of them is kept as well; loading them directly brought this to 4.3 GB.

The cost is that it is about half as fast as the 2B. Seven questions are a very small sample and say nothing about reliability. Re-evaluate when faster responses are needed, the host changes, or a new official small model appears. Changing the model changes the `provider:` name, so existing disclosure grants no longer apply. This is intended.

## 021 Adopted · Ember is an ordinary agent

- Ember has its own uid and agent credential, and its registered model provider is the local model `provider:qwen3.5-4b-q4_k_m`. Even on the same machine, the model is a party behind the agent, so both grants, `read` and `disclose`, are required; see 008. The purpose is always `ember chat`.
- The model has a single tool, `memory_search`, which Ember executes. There is no tool to write, approve or request. Even if text in a memory misleads the model, all it can do is search once more in content that is already permitted, and say wrong things.
- The service records the sources from the tool results. Sources that the model claims in its text have no effect.
- The core matches exact substrings, while the model supplies phrases. Ember first searches for the whole phrase, then word by word if there is no result, and splits Chinese words further into pairs of characters. One search makes at most 12 core calls and gives at most 4 results. The cost is that memories that are only partly relevant may come along; they count as sources too.
- Ember does not know whether memories it cannot read exist. So it cannot request access for the user, and can only say that it found nothing.
- The inference service has yet another uid, with only one Unix socket and no TCP. Ember does not share an identity with it, so a compromised inference process cannot read Ember's credential or conversation database.

The model decides itself whether to search; it is not forced to. It may answer without searching. The sources are then empty, and the page should show that there are none.

## 022 Adopted · Store references only, and erase answers when a withdrawal is found

The conversation database does not store the memories that were retrieved, only references: the identifier of the memory, its version and the fields received, with a fixed purpose. The agent channel does not return grant identifiers, so the references do not contain them, and the core decides each time whether something can be read. Titles and statuses are not stored either; they are fetched again for display.

Every answer records all the sources it depends on, including the sources of earlier answers in its context. This is written **before** the content is given to the model. Before showing the history, before each call to the model and before the final delivery, all these sources are read again through the core. If the core refuses any of them, the text of the answers that depend on it is **erased** in all conversations, and only a marker of the withdrawal remains.

Erasing was chosen over hiding. Answers often repeat the original text of a memory, and a hidden copy could still reappear through a defect, a backup or a later renewal of the permission. Nor would users who withdraw permission expect another copy to be kept. Costs and limits:

- Granting permission again does not restore erased answers; the question has to be asked again.
- Expiry cannot be told apart from withdrawal or deletion. The agent only sees “not there”, so expiry erases as well.
- Erasure happens at Ember's **next check**, not at the moment of withdrawal. Until someone opens or continues that conversation, the text is still in Ember's private database file, but no interface returns it. When the owner has successfully withdrawn, edited or deleted something, the gateway immediately asks Ember to check once, without saying what changed, so erasure usually follows at once. Expiry has no such trigger, and if Ember is unavailable at the time, it also has to wait for the next check.
- Text the user typed is not erased and is still shown. If the user repeated withdrawn content, Ember cannot recognize it. A question and answer whose answer was withdrawn no longer enters the context.
- Dependency is counted as “has been in the context”, without judging whether the model really used it, so more may be erased than necessary.
- When the core is unavailable or cannot decide, answers are only hidden for the time being, not erased.
- After a memory is updated, the grant for the old version remains valid, and the core does not tell the agent that there is a new version (008). Ember considers the source changed only if the new version is permitted as well. An owner who wants old answers to stop being valid after an update has to withdraw the old grant.
- SQLite uses `secure_delete` and deletes the journal file, but it cannot be guaranteed that nothing physically remains on the storage medium.

The alternative is to push notifications of withdrawal, which needs a new channel in the core for sending events to agents. Re-evaluate when immediate erasure is needed.

## 023 Adopted · Inference cache, and withdrawal during generation

- The inference service has only one slot, with the additional prompt cache and the slot interface switched off, no save path set and no prompt log written. The only cache is therefore the previous prompt.
- After a withdrawal is found, a conversation is deleted or Ember restarts, the whole slot is replaced by a request that is not allowed to reuse the cache, and only then is anything generated again. Before each generation, sources that may remain in the cache are checked too, even if they belong to another conversation. The erase interface of llama-server requires a path for saving to disk to be enabled first, so it is not used.
- During generation the sources are checked every 5 seconds, and a withdrawal stops the generation early. This only saves time; release does not depend on it. Originally text was released while it was generated, so about 5 seconds of text could still flow out after a withdrawal. This was **replaced by 024**.
- After the cache is replaced, the old content is no longer referenced, but the memory of the inference process is not zeroed byte by byte until it is overwritten or the process ends. Core dumps are switched off. The host's swap space is not dealt with.

The cost is that every check produces read audit records, and that the first token takes about 15 seconds longer after the cache is replaced.

## 024 Adopted · Answers that depend on memories are released as a whole after a check

**Basis.** The original implementation was measured with the real core and a stand-in model: after a withdrawal was committed, 114 more pieces of text were released, the last one 5.71 seconds late. This is not the problem that delivered content cannot be taken back. It is new release after a withdrawal, and that is not acceptable.

**Decision.** As soon as a turn depends on any memory, no `delta` is sent. Once the answer is written, its sources are checked one by one, and then the full text is given at once in `done`. The list of sources contains titles and shares the same check with the full text. If the check fails or the core is unavailable, only the marker that the answer is withheld is given. On cancellation, text not yet released is discarded. Text that does not depend on memories is still output piece by piece. The sequence is in [EMBER_IPC](EMBER_IPC.md).

Replacing the inference cache moved to another thread. It can take several seconds, and in the checking thread it would mean that a page of conversation is released only long after its check.

**Measured** (2026-12-30, this machine, real core, single uid, once for each item, a very small sample):

| One turn of the real model | Full text appears | First character, had it been output piece by piece | Audit rows |
| --- | --- | --- | --- |
| Short answer after a search (17 characters, twice) | 7.9 seconds, 8.8 seconds | 6.6 seconds, 7.5 seconds | 12, 15 |
| Follow-up that inherits sources and searches again (31 characters) | 14.2 seconds | 8.5 seconds | 24 |
| Long text after a search (174 characters) | 32.2 seconds | 6.5 seconds | 30 |

The final check itself takes about 9 milliseconds for 1 source and about 34 milliseconds for 4. Holding the text back adds no audit records: there was one check at the end before as well. Each check writes two rows per source, and there is one every 5 seconds during generation.

In 266 trials with the withdrawal timed to coincide with the last check, 200 were withheld, 66 had been released before the withdrawal completed, and none wrote out the full text after the withdrawal had returned. This does not prove that the window is zero.

**Cost and remaining race.** Short answers take a second or two longer. Long answers wait until everything is written, which can take over a minute at the limit of 700 tokens, so the page has to show progress. There is still a gap between the reply to the check and the write to the socket; the figures and what is in transit are in [security boundaries](SECURITY.md). The gap grows with the number of sources, because the core checks only one memory at a time.

**When to re-evaluate.** When the wait for long answers is unacceptable, or the core offers a method to check several references at once. The latter would shorten the gap and reduce the audit rows at the same time.

## 025 Adopted · The interface is in English by default, and user data is never translated

Requested by the owner; effective from this round.

Partly replaced by [030](#030-adopted--everything-in-the-repository-is-written-in-english): the project documents no longer stay in Chinese, and the demo samples no longer include two Chinese items. The rest stands.

- English is authoritative for the web page, the launcher, signing in, errors and Ember's fixed texts. There is no language switch. The project documents stay in Chinese and quote the interface texts in the original.
- **Memories, conversations and existing demo data are kept as they are**: not translated, not rewritten, not written a second time. New demo samples are mainly in English, with two Chinese items kept to try Chinese search and mixed text.
- The old prototype is not changed.
- Ember answers in the language of the question, whatever the language of the memory. Names, titles of works, code names, numbers and dates are quoted as they are in the memory. The statement that nothing was found and the mark “unconfirmed” also use the language of the question.

The core matches only exact substrings and does not understand translation. The search tool therefore asks the model for English and Chinese keywords at the same time, and Ember searches once with each set. The language rule in the prompt is not enough to hold a 4B model: after reading content in another language it switches to that language. So the program determines the language of the question and tells the model with every search result.

**Limits.**

- Whether something is found across languages depends on whether the keywords the model translated match the original text. Synonyms, proper names and rare translations are missed. This shows as “nothing found” and **must not be taken to mean that the memory does not exist**.
- Only Chinese and English are assured. Questions in other languages can be answered, but only Chinese and English keywords are used for the search.
- The method: after removing text in quotation marks and Chinese title marks, more Chinese characters than English words means Chinese; otherwise, if all letters are ASCII, it means English. An English question that quotes a Chinese title is therefore still answered in English. Other Western languages written without diacritics are taken for English.
- When the model reports content written in another language, it is translating. The wording may differ; the original text in the source is authoritative.
- “Quote as it is” is a demand on the model, not a guarantee. In tests it sometimes still translated a Chinese book title into English, or only added a translation next to the original.
- The 4B model may leave out the mark “unconfirmed”, even in short answers, so the service adds it instead; see decision 027. When asked for a long text, it may also add guesses that are not in the memory.
- A search can bring up memories that are only partly relevant, and the model has given the code name of another project as that of the project asked about; see decision 028.

The cost is several more core calls per search, and a system prompt that grew from about 460 to 544 tokens. For the first question, and for the first one after a withdrawal, the prompt has to be processed again: about 25 to 36 seconds measured on this machine, against about 8 to 15 seconds while the cache is valid. Re-evaluate when more languages are needed, or when misses across languages clearly affect use. The candidate solution is local vector search.

## 026 Adopted · Limits on waiting when the core hangs

**Problem.** When the core exits, every layer reports an error quickly. When the core hangs (the process is still there but no longer answers), this is not so. Before the fix, the real core was frozen with SIGSTOP and each path was measured:

| Path | Where it waits | How it used to end |
| --- | --- | --- |
| Opening the page, the lists in “My Data” | The gateway's call to the core. All requests share one connection and wait in turn | 60 seconds for the first, 20 seconds more for each one after it; opening the page once took about 120 seconds until everything had reported an error |
| `GET /status` | As above. With an existing connection it did not ask the core at all | 60 seconds, or immediately **the false report `ok`** |
| Listing conversations | Does not involve the core | Returns immediately |
| Opening the history, checking sources | Ember's call to the core; the limits of the gateway and of Ember are both 60 seconds | 60 seconds, falsely reported as `ember_unavailable` |
| Sending a message, searching | Ember's call to the core | 60 seconds, `core_unavailable`, with the message already stored |
| The check during writing, the final check | As above. Inference stops soon, but the end has to wait for the checking thread to give up the connection | 60 seconds, marker that the answer is withheld, nothing released |
| Approving, withdrawing, editing | The gateway's call to the core | 60 seconds, `outcome_unknown`. Editing reads before it writes, and stopped at the read |
| The gateway itself hangs | The browser | **No limit** |

Nowhere was content released, and nowhere was a late reply taken for the reply to the next request. The problems were waits that were too long, waits that added up one after another, and false reports.

**Decision.** First tell “not running” from “slow”, then set limits.

After connecting to the core, the client immediately closes its own writing direction. A running core reads the end and hangs up; a hanging one does not. This needs no credential, the core does not access the database and **writes no audit record**, and the core was not changed. All calls share one such connection, so asking repeatedly during a hang leaves only one behind. Each call asks once before it is sent, and again every 3 seconds while waiting for the reply. A core that is not running is therefore noticed within about 3 seconds, and one that stops during a call within about 6 seconds, while a busy core still has its full time.

| Layer | Limit | Basis |
| --- | --- | --- |
| Asking whether the core is running | 3 seconds | About 0.2 milliseconds when idle; at most 54 milliseconds with 4 cores fully busy and 3 more readers |
| The core itself | 15 seconds for the gate plus 5 seconds for the database | Existing values, unchanged |
| One core call of the gateway | 22 seconds | Longer than the core's own 20 seconds, so that the core's own refusal arrives first |
| All core calls of one read request at the gateway | 25 seconds, counted from receiving the request, queuing included | Longer than a single call |
| All core calls of one step of Ember | 25 seconds | As above |
| The gateway waiting for Ember | 30 seconds; health check 10 seconds; accepting a message 20 seconds | Longer than Ember's 25 seconds |
| Write requests | 25 seconds before sending, 22 seconds after sending, 10 seconds for reading back | 57 seconds in total |
| The page | Reads 40 seconds, writes 65 seconds, status and sign-in 15 seconds, sending 30 seconds, silence of the event stream 45 seconds | All longer than the gateway's; they matter only when the gateway hangs |

In the same measurement, with 4 cores fully busy, an agent reading one memory took a median of 0.15 seconds and at most 11.4 seconds, because the owner goes through the gate first. A fixed limit of a few seconds therefore cannot tell whether the core hangs. The sample is very small and was used only to find the order of magnitude.

**The model is not subject to these limits.** Whether the event stream is still alive is judged only by the keep-alive comments, not by the total duration. During writing the sources are checked every 5 seconds, and the turn is ended only when the core does not answer.

**Write requests.** If the core is not running, the request is not sent at all and the reply is `core_unavailable`, which means that it was definitely not carried out. Only a request that was sent and got no reply is `outcome_unknown`; the core may still carry it out after it recovers. Neither is resent automatically. A withdrawal whose outcome is unknown also makes Ember check again.

**Permissions do not change.** Silence is neither permission nor refusal: no text, titles or sources are released, and stored answers are not erased. After recovery they are shown only once they have been checked again.

**Cost.** One more short connection for each core call. The CLI and MCP use the same client and so also notice a hang early; their limit for a single call is still 60 seconds. A core that runs but is stuck internally is given up on only after 22 seconds; the status interface already reports it as unavailable after 3 seconds. Under extreme load an agent may wait out the core's 15 seconds at the gate, and that turn then ends as `core_unavailable`.

**When to re-evaluate.** When the core offers a liveness check that writes no audit record, or when false reports occur under normal load.

## 027 Adopted · The service states that a source is unconfirmed

**Problem.** The prompt requires the model to mark what is “unconfirmed”, but it sometimes leaves this out. The answer to `How often are backups made?` was correct but not marked, and a second tester reproduced this. The status is shown next to the source, but the answer itself reads like an established fact.

**Decision.** When Ember delivers an answer or reads one back, it adds a fixed statement at the end, based on the source statuses it has just checked. Only `user_confirmed` counts as confirmed; a status that is not authorized, unknown values and imported content do not. Disputed sources add another statement. The conditions and wording are in [EMBER_IPC](EMBER_IPC.md).

- **The model's text is not changed, and the statement is neither stored nor given to the model.** If stored, it would be out of date once the owner confirms; if given to the model, the model would imitate it.
- No protocol field is added, and the gateway and the page do not change.
- It is added even if the model has already mentioned it, unless the end is exactly the same statement. Saying it twice is better than judging whether two wordings are equivalent.
- The requirement in the prompt stays, because the model can say which item it is, while the fixed statement says only “at least one”.

**Cost.** In a conversation that builds on earlier answers, the sources of those answers count as well, so the statement may come from a memory that was not used in this turn. The alternative is a new field that the page displays. It would require changes to the contract, the gateway and the page, and other clients would still miss it. Re-evaluate when sources have to be marked sentence by sentence.

## 028 Adopted · Tell the model which search words a memory lacks

**Problem.** With the code names of two projects shared, Ivy and Ginkgo, the model answered a question about the code name of the project Birch with that of Ginkgo about half the time. No permission was exceeded, and neither the content nor the title of what was not shared appeared, but the answer was wrong.

**Cause.** Everything sent to the model was recorded each time. When the whole phrase does not match, the search goes on word by word and by pairs of characters (decision 021), and the words for “project” and “code name” brought up two similar memories. The title and body of each said clearly which project it was about, so no label was lost. The correct one did not exist or was not authorized, and should not have been returned anyway. So this was an **error in generation**: the material was right, and the model attached it to the wrong subject. The search shares the responsibility: it knew that these were only partial matches and did not tell the model.

**Decision.** Every memory comes with `lacks`, the parts of the search words that do not appear in it, and the results explain how to use it: if what is missing is the person, project or thing asked about, this memory is about another one and must not be used to answer. If none is relevant, only say that nothing was found. A different wording or a translated name does not count as missing.

- The program compares texts, and contains no names, projects or question patterns. Chinese has no word boundaries, so the parts that do appear are removed in pieces of two characters, and only what remains counts as missing. Other text is compared by whole words, ignoring case. For English, only regular plurals, possessives, -ed and -ing are recognized in addition; words that merely begin alike do not count as the same word. If both begin with a capital they may be names, and then, apart from the possessive, they have to be identical; so Roberts is not the plural of Robert.
- There are two sets of search words, Chinese and English. Only the one that fits this memory best is used, so asking in another language does not make a memory look irrelevant.
- **Only authorized memories are looked at.** Whether the thing asked about exists but is not shared, or does not exist at all, the model receives the same content, so the answer does not reveal that there are memories that are not shared.
- Whether to answer is still for the model to judge; the program does not delete results because of this. A missing word may only be a different way of saying it, and deleting would turn questions that were answered correctly into “nothing found”.

**Measured.** The real model, temperature 0.2, no fixed seed, with the questions and the number of runs written down beforehand. Judged by reading each answer. There were two stages, and the results apply only to the rules and samples listed in each table.

**Stage one, `lacks` added. The table below predates the correction to whole-word comparison and is not a result of the current code:**

| Question | Without `lacks` | With `lacks`, compared by the beginning of words |
| --- | --- | --- |
| The question above, with the same grants, order and two sources as in the page test | 10 of 20 wrong | 0 of 20 wrong |
| Another 16 questions, in Chinese and English, on code names, birthdays and places, 9 of which should be answered | 0 of 80 wrong | 0 of 80 wrong; all that should be answered were answered |
| 6 questions not used while adjusting, on vaccination dates and contract prices | 0 of 18 wrong | 0 of 18 wrong; all that should be answered were answered |

In the samples of stage one with the hint about missing words, the model also no longer listed the code names of other projects.

**Correction.** The early rule compared only the beginning of English words, or looked for substrings in the whole text. Martin and Martha, or Ann and Anna, were therefore taken for the same word and not marked as missing. The correction changed this to the whole-word comparison described above.

**Stage two, whole-word comparison.** Again the real model, with questions and numbers of runs written down beforehand. The control group uses the program of stage one with the hint about missing words; the whole-word group uses the current rules:

| Question | Compared by the beginning of words | Whole-word comparison |
| --- | --- | --- |
| Only Anna's birthday shared, asked about Ann's | 20 of 20 wrong | 0 of 20 wrong, 2 ambiguous |
| Only Robert's seat shared, asked about Roberts's | All 20 ambiguous, giving Robert's seat directly | 1 of 20 wrong, 17 ambiguous |
| Only Martha's contract shared, asked about Martin's, half in Chinese and half in English | 0 of 40 wrong | 0 of 40 wrong |
| Asked about the one with exactly the same name | All 20 answered | All 20 answered |
| The project Birch, answered wrongly before | Not tested | 0 of 20 wrong |
| Another 16 questions | Not tested | 0 of 80 wrong, 2 ambiguous |
| The 6 questions originally kept for checking, no longer used for the first time | Not tested | 0 of 18 wrong |

Ambiguous does not count as passed. On the Roberts question, the model explained that the memory says Robert, yet also said “Roberts's seat is 1408, unconfirmed”. The mark is correct, but what the model says can still mislead: **names that are extremely similar are not reliably solved yet**. The other 2 ambiguous answers were to the question which city Atlas is in: the memory says the Oslo data center and does not contain the word “city”, so the model said that the city is unconfirmed. Half of the questions about similar names were asked while the memory in question existed but was not shared, and half while it did not exist. Content that was not shared did not appear once.

**Cost and limits.** With partial matches the results are about one hundred tokens longer. Texts are compared, not meanings. If the model translates a name into a word other than the one in the memory, it may wrongly say that nothing was found. If a name is only part of another name (asked about “Ivy” when there is only “Ivy phase two”), it is not marked as missing. In English, marking too much as missing is preferred to assuming that words are the same: irregular forms (paid, children), derived words (painter), two spellings (center and centre, email and e-mail), and singular and plural when both begin with a capital are all marked as missing. Conversely, lowercase robert and Roberts, and different words that happen to fit the ending rules, such as new and news, are still taken as the same. The samples cannot prove that no more errors occur, and **the list of sources remains the basis for checking**. Re-evaluate when the model changes, or when wrong answers of “nothing found” are discovered.

## 029 Adopted · MCP clients as external recipients, writes become proposals awaiting review

2026-12-31 · Phase 3. Written in English, like the other documents of this phase. The design and its
limits are in [MCP_DESIGN](MCP_DESIGN.md).

- **An answer to an agent is a disclosure to whoever is behind it.** The core gives content only with a live `read` and a live
  `disclose` grant that match each other, for every agent and on every route. An agent without a declared provider gets
  nothing. This replaces the rule for `none` in [008](#008-adopted--semantics-of-read-and-disclosure-grants). After the provider changes, both grants must be approved again. The
  declaration is the owner's and cannot be verified. What a client says about itself is ignored.
- **No agent writes a memory.** Agents propose, the owner decides, and sharing the result is a further decision. Direct writes are
  refused with one fixed answer. Old write scopes stay as history without effect. Proposals are kept apart from memories. An
  approval is bound by a digest to the text and the conflicts that were shown, and takes effect once. A corrected text is the owner's and
  keeps a link to the proposal.
- **The upgrade ends every earlier approval once**, for all agents. The old data cannot show for which recipient something was approved. Ember's
  earlier answers from memories stay hidden for good, and their text stays until a source is withdrawn.
- **Asking for access needs a permission as well**, off by default, so an agent that only reads can leave nothing behind.
- **B is never told that its version is old**, because of decision 008, but every answer says that this is not known.
- **The way in is the existing launcher.** No new socket and no exception in the core.

Rejected: a flag for external agents. The core cannot tell a client of `hearth-mcp` from another program with the same credential,
so agents without the flag would have been a way around the rule. Rejected as well: direct claims as proposals, which put
unreviewed text among the memories. Cost: this breaks existing agents on purpose. All of them lose access until
the owner approves again, for a declared provider, and those that wrote directly have to propose. [UPGRADE](UPGRADE.md) says how. Re-evaluate
when a client can be given its own host account.

## 030 Adopted · Everything in the repository is written in English

2027-01-01 · Requested by the owner.

Documents, comments and sample data are all written in English. This replaces two points of [025](#025-adopted--the-interface-is-in-english-by-default-and-user-data-is-never-translated): that the project documents stay in Chinese, and that two of the demo samples are Chinese.

- The rest of 025 stands. Users' memories and conversations are never translated, and Ember answers in the language of the question.
- Chinese that the program or a test needs is written as `\u` escapes, with an English comment that says what it means.
