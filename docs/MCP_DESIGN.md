# Shared memory through MCP · design

2026-12-31 · Phase 3, issues 9 and 10. This is the design the implementation follows. What is
built and tested is in [ROADMAP](ROADMAP.md), how to connect a client is in [MCP](MCP.md).
Synthetic data only, see [decision 010](DECISIONS.md).

## What exists and what is missing

| Need | At the baseline | Missing |
| --- | --- | --- |
| Local stdio server | `hearth-mcp`, a thin client of the agent socket. No permission logic of its own | Guidance for a model, a way to learn its own purpose and scopes, a connection flow, client examples |
| Separate identities | One credential per agent, stored as a digest. In separated mode one uid per agent | A flow that puts a new credential in place for a client, and a way to remove it |
| Read, disclose | Grants for one version, set of fields, purpose, recipient and time | An agent without a declared provider reads with a read grant alone. See [the first rule](#4-two-rules-for-every-agent) |
| Propose | `memory_add` and `memory_update` write a claim directly, in scopes fixed at registration | A proposal that waits for the owner, a permission for it that can be given and withdrawn, and an end to direct writing. See [the second rule](#4-two-rules-for-every-agent) |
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

### The settings of the stdio process

`hearth-mcp` takes three variables: `HEARTH_AGENT_SOCKET`, `HEARTH_AGENT_CREDENTIAL_FILE` and `HEARTH_CORE_UID`. The last one
names the user the core must run as. In the separated layout the launcher sets it (`role_environment`). The
process connects, asks the kernel for the uid of the other side, and sends its credential **only if the two are equal**.

Whoever can set it wrongly can also set the socket and the credential path, and so already runs as the user who may read the credential.
A wrong value alone gains nothing: the real core is then refused. Together with a socket of the attacker's own it
would hand over the credential and allow made-up answers, which is why the three belong in a configuration that only the owner can write.

| `HEARTH_CORE_UID` | Behaviour |
| --- | --- |
| Set, equal to the uid behind the socket | Connects |
| Set, different | Refused, no credential sent. The message names the variable |
| Not set | The core must run as the **same user** as `hearth-mcp`, as in single-user mode. Otherwise refused as above, and the message says that it is not set |
| Malformed, empty or out of range | Refused before anything is opened |

It is never taken from the socket. That the user got only "Connection closed" was a defect. When it cannot start, `hearth-mcp` now
writes one line to stderr, answers the client's first requests up to `initialize` with a protocol error that has the same text and what to do,
and ends. The text names the setting, never a path, a uid, a credential or anything about the data.

**A complete configuration comes from Hearth, not from the user.** With the demo, a client's configuration has one
command, `hearth-demo … mcp <name>`, and no variables, because the launcher sets all three behind the client. On the direct
route `hearth-mcp config` prints a configuration that always contains all three, also when the uid is the same. A client that passes on
only what is listed therefore works. The credential itself is never in a configuration, only the path of its file.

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
same version, field and purpose. In the last column disclose was granted and then withdrawn. "Absent" means: equal to
the answer for something that does not exist, apart from the random request id.

**The baseline**, agent B registered with a declared provider. R: measured in the first independent run with the official
Inspector as the client. M: measured with the core at the baseline commit, over its socket.

| Tool | Connected only | Read only | Disclose only | Both | Disclose withdrawn |
| --- | --- | --- | --- | --- | --- |
| `memory_search` | absent R M | absent R M | absent R M | content R M | absent R M |
| `memory_list` | absent M | absent M | absent M | content M | absent M |
| `memory_get` | absent R M | absent R M | absent R M | content R M | absent R M |
| `memory_disclose` to its provider | absent M | absent M | absent M | content R M | absent M |
| `memory_disclose` to a third party | absent M | absent M | absent M | absent M | absent M |
| `access_request` | absent M | absent M | absent M | absent M | absent M |
| `memory_update`, not its own | absent M | absent M | absent M | absent M | absent M |
| `memory_add` without a scope | `forbidden` M | `forbidden` M | `forbidden` M | `forbidden` M | `forbidden` M |

With provider `none` the baseline gives content with a read grant alone (R). Its `memory_update` also tells an agent, by
`version_conflict`, that a memory it wrote has changed since (R).

**The new rule, for every agent on every route.** An agent whose provider is `none` or `unknown` is always in the first
column, whatever grants it has.

- T: checked in every column over the core's socket, by `test_every_way_out_in_every_state` in `tests/test_agent_rules.py`, with approvals of one field.
  That only approved fields are searched, ranked and counted is checked in `tests/test_core.py` and `tests/test_ipc.py`.
- P: checked in the column "Both" only, by `test_without_permission_nothing_can_be_left_with_the_owner`. The core decides it before it looks at grants.
- C: from reading the code. No test goes through the columns.

| Way out | Connected only | Read only | Disclose only | Both | Either one withdrawn |
| --- | --- | --- | --- | --- | --- |
| `memory_search`: items, snippet, ids, `total`, order, `lacks`, cursor | absent T | absent T | absent T | Fields that **both** grants name. Only those are searched, ranked and counted T | absent T |
| `memory_list` | absent T | absent T | absent T | same rule T | absent T |
| `memory_get` | absent T | absent T | absent T | Fields, if both grants name all that were asked for, else absent T | absent T |
| `memory_disclose` to its own provider | absent T | absent T | absent T | same rule T | absent T |
| `memory_disclose` to a third party | absent T | absent T | absent T | absent, unless a further grant names that party T | absent T |
| `memory_propose_update` | absent T | absent T | absent T | `waits_for_owner`. Never says that the base is old T | absent T |
| `memory_propose` | `waits_for_owner` T | same T | same T | same. Never says that something similar exists T | same T |
| `access_request` | `recorded` T | `recorded` T | `recorded` T | `recorded`, also for an absent id T | `recorded` T |
| `access_request`, `memory_propose` and `memory_propose_update` without permission | `forbidden` P | same P | same P | same, for any arguments P | same P |
| `memory_add`, `memory_update` | `propose_instead` T | same T | same T | same, for any arguments T | same T |
| `agent_profile`, tool list, server instructions | Its own registration only T | same T | same T | same. No counts, no memory ids T | same T |
| Errors | A fixed text for each code C | same C | same C | same C | same C |
| Resources, prompts, notifications, logging, sampling | Not offered C | same C | same C | same C | same C |
| stderr of `hearth-mcp` | An error code or an exception class C | same C | same C | same C | same C |

**What changes state.** Only `memory_propose`, `memory_propose_update` and `access_request` leave anything with the owner, and each needs
a permission that is off by default. All other calls, refused ones included, only add rows to the audit. A client may keep an old list of
tools, so the core refuses in any case, and before it looks at the arguments. The limit of waiting proposals
(`too_many_proposals`) and the rule that a repeated one is kept once depend only on the agent's own proposals. The reason
for a refusal is in the audit only.

Not measured: how long an answer takes. The work of a search grows with what the agent may read, not with
what is stored, but this was not verified.

## 3. What withdrawal does

It binds what the core releases after it. The exact end of the guarantee: once a withdrawal has returned, the **core**
hands no further answer based on that grant to its socket. An answer it handed over just before can still be on its way through
`hearth-mcp` and reach the client a moment **after** the withdrawal has returned. This gap is not closed. A second check in
`hearth-mcp` would make it shorter but not end it, because the pipe to the client has no common lock with the core either.

**It cannot recall anything.** The client has the text in
its conversation, perhaps in its own memory or on its provider's servers. The command and the page say this
where the owner stops sharing.

Read, disclose and propose are withdrawn one by one. Withdrawing read or disclose stops reading at the next request, also in
an open session. Withdrawing propose stops new proposals and leaves the waiting ones to the owner. Disabling
the agent ends all three and its credential.

## 4. Two rules for every agent

Both are enforced in the core, so they hold for `hearth-mcp`, for the launcher and for a program that opens the agent socket itself.
There is no option, no wrapper and no kind of agent that is exempt. The core cannot tell the routes apart and does not try.

### Content needs two live grants

A read grant **and** a disclose grant to the declared provider, for the same agent, version, purpose and fields, both not expired. An
agent whose provider is `none` or `unknown` has nobody a disclose grant could name, so it gets nothing.

`none` and `unknown` can still be registered. They mean "no recipient declared", which is a correct state for an agent that only
proposes. Refusing them would need a rule for what the owner has to declare instead, and would not make anything safer. Previewing or
approving a grant for such an agent is refused with `recipient_not_declared`, because the grant could not work.

**Declaring a recipient does not bring old grants back.** `grant_epoch` does not do this: it only ends deliveries that
were already prepared, and stored grants stay valid across it. An old read grant and an old disclose grant to `provider:x` would
start to work the moment the owner declares `provider:x`. So the agent and each grant get a number, `declaration`. It
goes up when the declared provider changes, a grant keeps the number under which it was approved, and only a grant
with the agent's present number counts. A number and not a time, because a clock can go back. After every change of
the provider **both** grants have to be approved again, also when it is changed back.

What happens to a database from before:

- Memories, audit and grant rows stay as they are. No consent is inferred and nothing is converted.
- **Every grant and every waiting request from before ends, once, for every agent, Ember included.** Nothing in the old data says for which
  recipient it was approved: the audit shows that a provider was changed, not from what to what, and a preview from before a change could be
  confirmed after it. So the migration gives these rows the number -1. No agent has it, and a trigger refuses new rows with it. This happens in
  the transaction of the migration. Later starts change nothing.
- An agent with `none` or `unknown` is refused from the first request on. The audit says `recipient_not_declared`. After a
  recipient was declared it says `approved_for_earlier_recipient` until both are approved again.
- The owner's list of grants says for each one whether it gives access (`gives_access`) and what is missing (`still_needed`).

### No agent writes a memory

Proposing is the only way in, and only an approval by the owner writes a memory. This needs neither a kind of agent nor a write
scope, so the column `external` of the earlier draft is gone.

- `memory_add` and `memory_update` leave the list of agent methods and `agent_add` no longer takes write scopes. The two **names**
  are still known, and are answered before anything else is looked at: no argument is checked and no memory is looked up. So the answer
  `propose_instead` is the same for a memory that exists, one that does not, one the agent wrote, any version and any scope. Its text
  names the two methods to use. Simply dropping the names would have given `forbidden`, which does not tell a client what to do.
- The refusal is audited as `memory.add` or `memory.update` with the reason `direct_write_removed`, without the arguments.
- Old rows in `agent_write_scopes` stay as history. Nothing reads them to decide anything. They are **not** turned into permission to
  propose. The owner's list of agents shows them as `former_write_scopes`.
- `memories.writer_agent_id` stays as history too. The owner manages these memories. Existing claims keep their status, author and versions.

Permission to propose is a new table of scopes for each agent, which the owner can change at any time.

**Export and import.** The portable format does not change. An imported agent is disabled, has no credential and `unknown` as its
provider, imported grants are inactive, and neither write scopes nor permission to propose are in the format.

### The unconfirmed sample of the demo

At the baseline the sample agent `notes-agent` writes three claims itself, among them "Storage plan". New demos get
them through the owner's own `import`: the demo registers `notes-agent`, writes a bundle with three claims by that agent's id, and imports it as the
owner. An import accepts `agent_claim` and the author as they are and never confirms anything, so the page still says "Said by an agent".
This adds no way in for an agent: the import exists on the owner's socket only. The seven steps do not change. `notes-agent` gets the
made-up provider `provider:sample-notes`, because with `none` its request for "January goal" could no longer be approved.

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
  text. `evidence` is carried over unless the owner changes it. The memory belongs to the owner, so no agent can update
  it.
- **The approval is bound to what was shown.** The review has a digest over the proposal, the current
  version of its target and all conflicts. If any of them has changed, approving fails with `conflict` and the owner
  has to look again.
- **It takes effect once.** The decision and the new version are one transaction, and only a waiting proposal can be decided. A second approval,
  whether repeated, sent at the same time or sent again after an unknown result, is refused with `already_decided`. The proposal then says
  what was decided and which version it became.
- Approving shares nothing with anybody, not with the author either.
- An update names a memory and the version it is based on. The agent must be able to read exactly that version
  at that moment.
- The same proposal sent twice by one agent while the first waits is kept once. The answer is the same.
- At most 50 wait for each agent. The next one is refused with `too_many_proposals`.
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

**Requests and previews are bound to it too.** A request keeps the number under which the agent asked. After a change it can only be denied
(`request_outdated`), and the agent has to ask again. The digest of a preview covers the number of the agent, and of an agent that would
receive. In the transaction that writes a grant the core checks again that the request still waits and asks for exactly this (agent, version,
fields, purpose, action, recipient, duration), and that the preview would be the same now. A refusal changes no request. Proposals are not
affected by a change of provider.

### Old answers of Ember

Ember keeps its answers and erases one when the core refuses a source. Without more, the first look after the upgrade would erase
all of them. Its store does not say which approval an answer rested on, so new approvals cannot justify an old answer either.

- The migration of Ember's own store marks, once, every answer that used a memory. A marked answer is never shown and never given to the
  model, whatever is approved later. The upgrade erases nothing.
- Its sources are still checked, and a withdrawn, expired or deleted one erases it. What counts is the approvals of its time: if they no longer
  cover one of its sources, by the rule they were made under, the first check erases it, whatever has been approved since. A withdrawal that
  Ember has not seen yet is therefore not hidden by a new approval. If another old approval still covers the source, the text stays, hidden.
- The end of a newer approval for a source erases it too, unless another newer one covered the same fields at that moment. So does a change of
  provider since the upgrade, because it is a decision about who receives the data. The exception is an Ember that had no declared recipient
  (`none` or `unknown`): the upgrade makes the owner name one, so naming the first is no withdrawal. Every later change is one.
- Ember asks this with `memory_get` and `before_upgrade: true`. The core answers `approval_ended` if the old approvals still count, else
  `not_found`, and never content. Without that parameter it answers `approval_ended` only where a read is refused.
- An answer made after the upgrade follows the new approvals only. An old withdrawal never erases it, even if it used the same version as an
  old answer: Ember keeps and erases the two groups apart.
- Only the agent registered as `ember` at the time of the migration gets that answer. The mark is set in the migration and by nothing else.
  Every other agent gets `not_found`, so nobody outside learns that a record still exists.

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

`newer_shared_version` is taken from the same set that decides what B may read at this moment: both grants, this purpose, not
expired, at least one field in common. If any of these is missing for v2, B sees null. Telling B more, for example "not current",
would tell it that the owner has written something it was not given, and roughly when. That is a fact about a record it has no grant for.

`version_note` says that each item is the version the owner approved, that Hearth does not say whether a newer
one exists, and that it must not be presented as current without saying so. So nothing old is presented as current,
and nothing is given away.

The owner is told instead. Approving an update lists the grants that still cover older versions, and the owner has to
say whether to stop them (`revoke_older_grants`). They are stopped in the same transaction.

## Tools

The core checks every call against the full schema. What `hearth-mcp` lists is guidance.

| Tool | Listed | Input | Output |
| --- | --- | --- | --- |
| `memory_search` | always | `query`; optional `scope`, `limit`, `cursor`, `purpose`, `match` | `total`, `items` (`memory_id`, `version`, `newer_shared_version`, `fields`, `source`, and `lacks` for a partial match), `next_cursor`, `note`, `version_note`, `cite` |
| `memory_list` | always | the same without `query` and `match` | the same without `lacks` |
| `memory_get` | always | `memory_id`, `version`; optional `fields`, `purpose` | `fields`, `version`, `newer_shared_version`, `purpose`, `recipient`, `version_note`, `source`, `cite` |
| `memory_propose` | with permission to propose | `scope`, `kind`, `title`, `body`; optional `evidence`, `occurred_at` | `status: waits_for_owner`, `note` |
| `memory_propose_update` | with permission to propose | `memory_id`, `base_version`, `kind`, `title`, `body`; optional `evidence`, `occurred_at`, `purpose` | the same |
| `agent_profile` | no | none | `name`, `declared_provider`, `purpose`, `propose_scopes` |
| `access_request` | with permission to ask | as before; `purpose` optional | as before |
| `memory_disclose` | no | as before; `purpose` optional | as before |

**What a result supports.** `memory_get` without `fields` gives everything the agent may receive. If one named field is not granted, the
answer is `not_found` and says nothing about the others. `hearth-mcp` adds a fixed `note` to searches and lists: a list is what is shared and
not a search result, a partial match names the missing words, and if no item is about what was asked, the answer is that nothing shared was
found. It depends only on the items returned, so an empty answer reads the same whether something is hidden or not.

**The source to name.** What a model reads last before it writes is the answer of a tool, so the request to cite stands there too and not only in the
server instructions. Every memory whose content is given has a `source`, `<memory_id>, version <n>`, and the answer ends with `cite`, a fixed sentence that asks to
name the source of each memory used, and none that was not used. `source` never holds a title or a text: stored text stays in `fields`, so it cannot
become part of something that reads as an instruction. An empty answer and a refusal have neither, and are the same as for a memory that does not exist.
Whether a model heeds this is up to the model. The tests here do not show it. One small model did in one client, with the exceptions in the [roadmap](ROADMAP.md#phase-3--outside-mcp-clients).

**The answer to a proposal** is `waits_for_owner` with a fixed `note`: it is not remembered yet, and the owner may change or reject it. It is the same whatever else is
remembered, waiting or in conflict.

Every agent that comes through `hearth-mcp` gets this list. That makes eight methods on the agent socket: seven before, minus the two for writing,
plus three. `note`, `version_note`, `source` and `cite` are added by `hearth-mcp`, everything else comes from the core.

**Purpose.** It is something the client says, so it is not proof of anything. A grant matches only its exact purpose, and an unknown one is answered
like an empty store (M). So a made-up purpose cannot widen access, but it can hide what was shared, and the model then
reports that nothing exists. In the first run a model filled in a purpose by itself. A model cannot know the right one, so it is no longer
asked: the owner sets one purpose for the agent, the core uses it when a call names none, and the listed definitions then
do not have the parameter. Without one set, the parameter stays in the definitions, and a call that names none is answered like an empty store. A call may still name one, and gets nothing if it is not the granted one.

**Size of the definitions.** The seven definitions are 4,965 characters of JSON. That is roughly 1,300 tokens, and the local model reads about
28 tokens per second ([decision 020](DECISIONS.md)), so they alone may take some 45 seconds. This fits the timeout in the first run, but it is
an estimate. The new list has three definitions, and six with both permissions. A test keeps the six below 2,800 characters if the owner has set the
purpose. Without it the parameter adds some 430. The
core's checks do not depend on what is listed.

**When a client uses them.** The server instructions and descriptions ask it to search when earlier decisions,
preferences or project context matter, and to propose only durable decisions, not everything that was said. Whether it does so is up to
the client and its model. Results are reported in three groups: protocol checks by a script, a scripted stand-in that
chooses tools, and tools chosen by a real model in a real client.

## Search with several words

At the baseline every word of a query has to be in the title or body (`search.match_score`), so "Atlas colour" does not find
"Atlas green". A model asks in words of its own, so this happens often, and the empty answer reads as "there is nothing".

| Option | For | Against |
| --- | --- | --- |
| Description that asks for short queries and a retry | No change in the core | Depends on the model. In the first run the model was not tried on a retry |
| **Partial matches, ranked, each with the words it lacks, as an option of the search** | Works in one call and with any client. Ember does this already | An answer can be about something else. `lacks` says so, but the model has to heed it |
| Synonyms, or a vector index | Would also find other wordings | New dependencies, and an index over everything is exactly what may not influence the answer |

**Implemented: `match`, an option of `memory_search`.** `all` is the default and the present rule. `any` allows partial matches, and `hearth-mcp` sets it when
a call does not. Ember does not set it, so its results stay the same. The option is about ranking only, never about access. The description asks for
one to three key words, and says that a record that lacks the name asked about is about something else.

- If anything contains all words, only that is returned, as before. Otherwise come those that contain a part of the query.
- The words are compared as Ember compares them ([decision 028](DECISIONS.md)): whole words in most scripts, with regular English endings, and
  Chinese piece by piece, two characters at a time, because it has no spaces. The code is moved to a module of its own and used by both.
- Order: how much of the query is covered, then the newest. What covers less than half of the best one is left out.
- `lacks` lists the words that are missing. If the thing that was asked about is among them, the text is about something else.
- **It only ever looks at fields the agent may receive at this moment.** Words are weighed by their length, never by how often they occur
  anywhere. Items, `total`, order, `lacks` and the cursor are computed from that set alone.

**Known limit:** Phase 2 showed that a model may still mix up similar names, although it is told which words are missing.

It does not find synonyms or translations. An empty answer still does not prove that nothing exists, and the description says so.

## Owner methods

| Method | Purpose |
| --- | --- |
| `agent_add` | New and optional: `purpose`, `propose_scopes`, `may_request_access`. No longer: `write_scopes` |
| `agent_provider` | As before. After a change every grant of the agent has to be approved again |
| `agent_purpose` | Set the purpose used when a call names none |
| `agent_proposing` | Give or withdraw proposing in one scope |
| `agent_requesting` | Give or withdraw asking for access |
| `proposal_list`, `proposal_get` | Waiting and decided proposals; one with its conflicts and digest |
| `proposal_approve` | With the digest, optionally a corrected text, optionally as the next version of a listed memory |
| `proposal_reject`, `proposal_delete` | |

The gateway passes these on under `/proposals` and `/agents/{id}/…`, see [WEB_API](WEB_API.md). It decides nothing itself.

## Migration 3

New columns: `declaration` on agents (0), grants and access requests (-1 for the rows that exist), `agents.purpose`,
`agents.may_request_access` (off), `agents.told_of_upgrade` (set for `ember` only) and `audit_events.proposal_id`. New tables:
`agent_propose_scopes` and `proposals`. The trigger that keeps a grant's terms unchangeable is replaced by one that covers `declaration` too.
No row is removed, and no old column of a row is changed. What changes is what the core does with
old rows, as described [above](#4-two-rules-for-every-agent). As with every migration the database is copied first. An
older program refuses the migrated database. The portable format stays at version 1, and proposals, like access requests, are not in it.

## Which files change

| Part | Files |
| --- | --- |
| Core | `migrations/0003_proposals.sql`, `proposals.py` (new), `agent_service.py`, `owner_service.py`, `methods.py`, `dispatch.py`, `model.py`, `audit.py`, `transfer.py`, `matching.py` (new, moved from Ember) |
| Client side | `mcp_server.py`, `client_config.py` (new), `owner_cli.py` |
| Demo | `isolation/demo.py`, `isolation/real_core.py`: connect, disconnect, `mcp`, client configuration |
| Gateway | `web/owner.py`, `web/app.py`, `tools/web_fixture.py`, `tests/web_contract.py` |
| Page | `web/`, by the page's own branch |
