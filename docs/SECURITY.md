# Security boundaries · design and verification requirements

Phase 1 and 1.5 implement part of the policies below; see the last section. The core is already a separate process. Isolation by the operating system has been verified only within a user namespace. Development uses only synthetic data.

**Agents with the same privileges are not isolated.** An agent that runs as the same operating-system user or can use sudo can bypass all interfaces, read and change the database file, the credential files and the backups directly, and also impersonate the owner by using the owner commands. Interface permissions only constrain access through MCP and cannot isolate a malicious local agent.

Before real data, separate service accounts, file and process permissions, restricted IPC and a separate confirmation channel for the owner must be tested in practice. An agent with the same privileges as the service, or with high privileges on the host, can read the database, backups and process contents directly. Where isolation is not possible, connecting real data is forbidden. A compromised host administrator is beyond what the application layer can protect against.

## Deny by default

1. Determine the principal, the session and the owner from the trusted connection. Every agent, Space, automation and model service is registered separately. Model output, Markdown and tool results have no right to change policy. An agent must not approve for itself, confirm on behalf of the user or pass permissions on by itself.
2. A grant is bound to the principal, the action, the version of the object, the fields, the scope, the purpose, the recipient, and the start and end time. Reading, disclosing, exporting, writing and administering are decided separately. Confirming a fact and allowing it to be shared are two independent decisions. Disclosure to B and to the model provider behind B are approved separately, and an unclear chain of recipients is refused. A purpose is bound to a controlled workflow; what the recipient does after delivery cannot be guaranteed.
3. Work out the currently permitted set first, then match, sort, count, summarize and page. Revealing the existence, titles, snippets, global term frequencies or hit counts of unauthorized records is forbidden. No permission and not existing give the same response. Query caches are separated by principal, purpose, recipient and authorization generation. Leaks through timing have to be tested separately.
4. By default, derived data takes the intersection of the permissions of all its sources, and inherits the strictest sensitivity level and the earliest expiry. When a source is withdrawn, deleted or changes version, the results concerned are disabled immediately; asynchronous cleanup must not extend how long they are visible. If the dependencies are incomplete, refuse.
5. Coordinate withdrawal and final delivery through the same serial gate. A withdrawal is made persistent and increments the authorization generation. Before sending, the latest state and validity are checked again within the gate, and old queues and old caches are refused. The first version limits the size of a single delivery; an extension to streaming needs a check for each piece. Content already handed to the recipient or the transport layer cannot be taken back.
6. The audit log records the principal, the request, the identifier and version of the object, the action, the purpose, the recipient, the time, the result and a reason code. Text, original queries and credentials are forbidden in it. It distinguishes permission, attempt and actual delivery, and after a crash does not assume that a delivery succeeded. If policy or audit is unavailable, delivery is refused.

## Storage and operation

- An import is limited to the root directory the user chose. It refuses paths outside it, escapes through symbolic links and irregular files, and limits sizes. Spaces use separate storage, a controlled runtime and resource quotas; network, host files and arbitrary commands are forbidden by default.
- Deletion makes text, history, derived data, caches, indexes and managed exports inaccessible immediately, then cleans up and verifies. It prevents sync from importing deleted items again. Deletion of external copies cannot be guaranteed. Explain backup rotation and physical remains; immediate erasure cannot be promised.
- By default a recovery disables all old grants, connections and jobs waiting to be sent, checks the latest deletion records, rebuilds the indexes, and has the owner approve again. If trusted deletion records are missing, the recovered set is quarantined and must not go online automatically.
- Encryption at rest, key recovery, the retention period of the audit log and the implementation of isolation still have to be decided. When a problem is found, stop the deliveries concerned, keep a redacted audit log, and notify the owner privately; avoid publishing samples.

## Implementation status of Phase 1 and 1.5

**Implemented, with automated tests**

- Identity comes only from the credential, and the database stores only its SHA-256. Agent and owner credentials cannot be used on each other's channel. Approval happens only in the owner command, which first shows the recipient, the chain of recipients, the version, the content, the purpose and the validity period; what is approved is bound to what was shown. MCP has no approval tools and does not use elicitation.
- Denied by default, and checked again on every read. Agents cannot write memories, only propose; approving a proposal does not give the proposer permission to read it either. Refusal and non-existence return the same error. Data, grants, generation and audit are committed in one transaction. If policy or audit is unavailable, the request is refused.
- Withdrawal, expiry, a version update, and a change of purpose, fields, recipient or model provider all invalidate an old grant. The delivery gate checks again under the write lock.
- Deletion clears the text, history and sources and disables the grants, leaving only identifiers and digests. The same source path, the same file content or an old bundle cannot bring it back.
- A source directory must be approved by the owner. The owner command opens the directory level by level and passes in the descriptor, and the core checks that its current path equals the approved path. The scan proceeds level by level through descriptors, so replacing something with a link in the middle cannot lead outside the root directory either. For the import rules see [decision 009](DECISIONS.md).

- Only the core process opens the database. Clients do not import the storage module and accept no database path; when the core is stopped they only report that it is unavailable. A data directory or runtime directory can have only one core.
- Each of the two sockets has its own allowlist of methods. A credential or method used on the wrong channel is refused and audited. The credential, the agent's state and the grants are checked again on every request.
- In separated mode, an agent's credential is valid only under the uid the owner registered for it. This is checked at the handshake, on every request and at the delivery check. A change of the registration immediately invalidates sessions already open. An agent that obtained someone else's credential is refused; the audit log records the real uid and does not treat the owner of the credential as the actor. If the startup arguments are inconsistent, the core refuses to start and does not downgrade.
- The delivery check, the audit record and writing out the response are completed while holding the gate once. After a withdrawal returns, content under the old grant is no longer written out. The owner goes first; a withdrawal waits at most for one request in progress and its 1-second limit for writing out.
- Malformed, oversized or late frames and extra descriptors affect only their own connection. A write whose response was lost reports `outcome_unknown` and is not retried automatically.
- A hanging core is treated as unavailable: every wait has a limit, no text, titles or sources are released, stored answers are not erased, and everything is checked again after recovery. Late replies are discarded together with the connection. A write request already sent may be carried out only after the core recovers, so a withdrawal whose outcome is unknown **must not be taken to mean that sharing has stopped**; the state of the grant has to be read again. For the limits see [decision 026](DECISIONS.md).
- The core refuses directories with an unsafe owner, mode or link, and parent directories that other users can change. It only cleans up sockets it left behind itself.

**Local web entry (Phase 2, implemented, with automated tests)**

- Binds only to 127.0.0.1, checks `Host`, `Origin` and Fetch-Metadata, and has no CORS. A sign-in code works once, is valid for 10 minutes and is submitted only by POST; the gateway stores only its digest. Sessions exist only in memory.
- Both reading and writing need two secrets: the cookie and the tab token. If either is missing, the answer is 401. The browser sends the cookie to every port of 127.0.0.1, so the cookie alone gives neither data nor the token, see [decision 016](DECISIONS.md).
- The browser does not get core credentials, socket paths or tokens. The gateway only calls existing methods of the owner channel and makes no permission decisions itself. Logs contain only the kind of error, without paths, queries or content.

**Ember (Phase 2), implemented, with automated tests**

- Ember and the inference service each have their own uid. Ember reads only through the agent channel and has no code for the owner channel. For content to reach the model, both a read grant for Ember and a disclosure grant for the local model are required.
- The inference service listens only on one Unix socket restricted to a group, runs offline and writes no prompt log. The gateway can only pass in user input and conversation identifiers.
- Memories that were retrieved are not stored, only references. History, context and the inference cache are checked again before use, and when a withdrawal is found, the answers that depend on it are erased, see [decisions 022 and 023](DECISIONS.md). When the core is unavailable, Ember neither answers nor shows history that has sources.
- The text of memories is given to the model as untrusted material. The model only has a search tool and cannot write, approve or widen permissions.

**Limits of Ember**

- **Delivered** and **newly released** are two different things. Delivered means content already written to the gateway's socket; it cannot be taken back, and the page can only clear it from view. Newly released means content written out only after a withdrawal was committed, which must not happen. Answers that depend on memories are therefore held back as a whole, their sources are checked one by one once they are written, and then they are released at once, see [decision 024](DECISIONS.md).
- **Remaining race**: the core's reply to the last check and Ember's write to the socket share no lock. Sources are checked one by one, so the window starts at the reply for the first source: measured at about 0.4 milliseconds for 1 source and about 26 milliseconds for 4 (37 at most). The same holds for reading a page of an old conversation, about 1.2 seconds with 80 different sources. A withdrawal committed during this time may be too late for this release. After that there is the time in transit in the gateway and the browser, which was not measured.
- Erasure happens at a check. After withdrawing, editing or deleting through the web page, the check follows immediately; on expiry, after a withdrawal through `hearth-owner`, or if Ember was unavailable at the time, it waits for the next check. Text the user typed is not affected.
- A small model makes mistakes: it may not search, may misread, may attribute what is said about one thing to another, and may repeat malicious text from a memory. The list of sources says what it read; it does not prove that the answer is correct. When a source is unconfirmed, the service adds the statement and does not rely on the model.
- Old prompts may remain in the memory of the inference process and in the host's swap space. Processes with the same uid and the host administrator are not restricted.
- Every check within a turn writes read audit records, so the audit log contains more reads by Ember than questions by the user. `released` in these rows means that the core released the memory to Ember. It does **not** mean that the answer was released or delivered to the user: after the check the answer may still be withheld.

**Outside MCP clients (Phase 3)**

- Every agent needs two live approvals for the same version, fields and purpose: `read` for itself and `disclose` for its declared provider.
  Without a declared provider it gets nothing. A change of provider ends all access. See [decision 029](DECISIONS.md) and [MCP_DESIGN](MCP_DESIGN.md).
- Agents cannot write. A proposal changes no memory, search result or export until the owner approves it, and approving shares nothing.
- Proposing and asking for access are permissions of their own, off by default. A refusal is the same whatever exists.
- The declared provider cannot be checked. A client that uses another one without the owner's knowledge keeps its access.
- A client under the owner's account can start the launcher for any agent or for the owner. Separate users for agents protect against mistakes
  of a server process and against credentials that lie around, **not** against a hostile client under that account.
- Withdrawal ends what the core gives out. What a client, its history or its provider already has stays there.

**Known limitations**

- A web session can do whatever the owner can do. A program that can read the browser process, the browser profile or the script environment of the page (browser extensions included) can obtain both secrets.
- Other users on this machine can connect to the gateway's port and use up its connections, making the page slow or unavailable, but they get no data.
- After the gateway restarts, all sessions are invalid and signing in needs a new sign-in code.
- Single-user mode provides no isolation between agents and does not check uids; `hearth-owner status` says so. Isolation is out of the question unless every agent has its own uid. Agents that share a uid are in the same trust domain and can read each other's credentials and process memory.
- `released` in the audit log means released to the transport layer, not that the other side received it. Content written to the socket before a withdrawal returned cannot be taken back; the bridge on the agent side may pass it on only later.
- The agent states its purpose itself, and passing content on after reading it cannot be prevented either. `memory_disclose` only records and approves disclosures that are requested voluntarily.
- Deletion records contain the file path and the SHA-256 of the content, so someone who can read the database can verify guesses. A copy whose content was changed and whose path is different is treated as a new file.
- Deletion does not affect bundles already exported or the automatic backups made before migrations; the owner has to clean those up. A backup may contain grants that were withdrawn later and must not simply be put back into use.
- Before sending a credential, clients check that the uid of the peer is the configured core user. An impostor under the same uid cannot be recognized.
- The number of agent connections that have not completed the handshake is limited per uid, but a party with several credentials or uids can still fill up the agent socket. A process that can connect to it can also occupy the gate repeatedly, for at most 1 second each time, making other agents slow or unavailable. It cannot take the owner's connections. Refused handshakes and requests are audited, so the log grows because of them. Connections closed because the channel is full, or because the uid has too many unauthenticated connections, are **not audited**; otherwise an unauthenticated party could flood the audit log and occupy the write lock in this way. The full list is in the [IPC contract](IPC.md).
- Checking a source directory depends on `/proc/self/fd` of Linux. If the core and the owner see different paths, the import is refused. In a separated deployment the core account must also be able to read the files in the directory; passing in only the directory descriptor does not get around file permissions.
- A uid registration has meaning only for the user namespace the core is in and for this host. In a different environment an old registration may point to another user, so the owner has to register again. The same applies when the system reassigns a uid to someone else.
- An agent that hands its socket to another process after connecting is voluntarily passing on its own session; the core cannot notice this.
- Expiry relies on the system clock, and setting the clock back extends grants. A lost owner credential cannot be recovered, and it cannot be rotated either.

**Not implemented or not verified**

- **Preconditions for real data**: a separate core process and restricted IPC are implemented. Isolation by operating-system permissions, and the tests that agents cannot read the database and the owner credential, have passed only with synthetic data in an unprivileged user namespace on this machine. **Real host accounts and actual agent products are not verified.** The outer account owns the namespace and can still bypass this. `NoNewPrivs`, the clearing of descriptors and the termination of the process tree, which the launcher provides, were also verified only in that environment; a host deployment needs its service manager to provide them separately. Until all of this is met, connecting any real data is forbidden, see [decision 010](DECISIONS.md).
- Encryption at rest, and measurement of leaks through timing. The core has no streaming delivery. Ember streams only text that does not depend on memories; everything else is released as a whole after a check.
- Background jobs, automatic retries and query caches do not exist. The only derived content is Ember's answers. The corresponding requirements for withdrawal are not verified.
- Full recovery from a backup, and quarantine when trusted deletion records are missing. At present an import into an empty database only guarantees that it brings no permissions; it does not discover deletions made after the bundle was created.
