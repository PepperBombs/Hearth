# Delivery and acceptance

The implementation status of Phase 0 to 2 is in their sections, and that of Phase 3 in [Outside MCP clients](#phase-3--outside-mcp-clients). None of the other phases is implemented. Every phase keeps reproducible inputs, steps, observed results and records of failures.

## Phase 0 · Initialization

A separate main repository, reachable links in the documents, a check of the commit diff and the working tree, no remote configured. If there is no prototype, record the gap.

## Phase 1 · Personal Server Core

First deliver one end-to-end path that works offline. It runs with synthetic data, a real database on disk, two separate local MCP clients and separate actions by the owner, and does not depend on an LLM.

1. A writes version 1 of the project decision D. A private record P that only the owner can see is set up in advance. At first B can read neither.
2. The owner approves that B reads the specified fields of D for the project handover, and they are delivered to B. A fails to approve for itself.
3. B reads the exact authorized fields and version in a new session. Check the audit record of the permission.
4. B cannot discover P by ID, keyword, list or paging. When P is added or removed, the number of hits, the order, the snippets and the error responses stay the same.
5. The owner withdraws the grant and waits until the withdrawal is committed.
6. B is refused in both the original session and a new one. Pausing after a search, withdrawing and then delivering must be refused too. Caches, derived summaries and retried jobs must not be a way around this. Check the audit records of the refusals.
7. After a restart with the same data directory, the owner can still read D, B is still refused, and the versions, audit and withdrawal records are complete. Also test that a valid grant survives an ordinary restart.

To complete the phase, also verify that importing the same Markdown again does not write it again, that paths outside the root fail, that update conflicts can be traced, and that a new version, expiry, a wrong purpose and an added model provider cannot reuse an old grant. Verify search for short Chinese words, the round trip of an authorized export and an import into an empty database, that history, indexes and managed exports are no longer visible after a deletion, and that restoring an old backup neither revives grants nor delivers anything automatically. Before real data is used, the [isolation requirements](SECURITY.md) have to be met as well.

**Status.** Steps 1 to 7 have been verified by `tests/test_e2e.py` with a real database on disk, a separate core process, two sockets and MCP stdio sessions. Update conflicts, expiry, purpose, model provider, short Chinese words, repeated Markdown import, the round trip into an empty database, and that deleted items cannot be brought back have tests too. Not completed:

- Derived summaries and background retries do not exist, so the corresponding part of step 6 is not verified.
- Deletion does not clear bundles that were already exported.
- Full recovery from an old backup and the quarantine area are not implemented. Only that an import does not activate old grants was verified.
- Not verified with real MCP client products, other architectures or large amounts of data.

**Changes from Phase 3 on.** In step 1, A no longer writes directly but proposes, and the owner approves. In step 2, two things have to be approved: reading, and disclosure to B's model provider. The tests above were changed accordingly.

## Phase 1.5 · Isolating the core process

The core process has the database to itself. The MCP bridge and the owner command access it only through their own restricted sockets, and do not fall back when disconnected. The interface is in the [IPC contract](IPC.md).

**Implemented and tested.** The seven steps of Phase 1 were verified again through the real core, the sockets and MCP stdio. `tests/test_ipc.py` covers channels, identity, frames, descriptors, grant conditions, withdrawal and audit failures. `tests/test_core_process.py` covers startup checks, single instance, crashes, restarts and lost responses. `tests/test_client_isolation.py` proves that the clients never open the database.

All the tests above run as the same system user and prove only the separation of processes. In addition, `tests/test_isolation_real.py` runs the real core, the owner command and two MCP bridges under four different uids in an unprivileged user namespace. It repeats the seven steps and verifies that the system refuses unauthorized access by agents, that the core refuses wrong or swapped credentials and those whose uid does not match, and that changing a binding invalidates the session, see [isolation environment](ISOLATION_ENV.md).

**Not verified.** Real host accounts, actual agent products, and more than two agents. Real data is still forbidden, see [decision 010](DECISIONS.md).

## Phase 2 · Ember service

Ember, as an ordinary agent, uses a real local model to search the permitted memories and answers with sources. Conversations survive restarts. The interface is in [EMBER_IPC](EMBER_IPC.md), the trade-offs in [decisions 020 to 024, 027 and 028](DECISIONS.md).

`tests/test_ember_agent.py` uses the real core and a **stand-in model**, and covers one of the two grants missing, withdrawal, expiry, deletion, changes, withdrawal during generation, interruption of the core, restart and cancellation. `tests/test_ember_release.py` checks that no more text is released after a withdrawal is committed, and that cancellation, errors and interruption of the core do not leak what was held back. `tests/test_ember_notices.py` checks the statement about unconfirmed sources, `tests/test_ember_partial.py` what the model is told about partial matches. `tests/test_ember_service.py` covers the sockets, the processes and the checks at installation. `tests/test_ember_real.py` is the acceptance test with the real model, the real core and separate uids. It needs the model directory; otherwise it shows as skipped, which counts as not verified:

```sh
HEARTH_EMBER_MODEL_DIR=<model directory> python -m pytest tests/test_ember_real.py -s
```

**Not verified.** Real host accounts, other architectures, long running times, search quality with many memories, and how often the model's answers are correct.

## Phase 2 · Local web entry and demo

The web gateway connects the owner channel and Ember to the browser. The contract is in [WEB_API](WEB_API.md), how to start it in [DEMO](DEMO.md), and the trade-offs in [decisions 016 to 018 and 026](DECISIONS.md).

- `tests/test_web_gateway.py`: the real gateway and core, with a stand-in for Ember; verifies only the protocol. Covers signing in, the two secrets, origin checks, paging, sharing, withdrawal, errors and disconnection.
- `tests/test_web_browser.py`: a real headless Chrome; verifies cookies, tabs, the CSP and other ports. It uses a minimal page, not the real front end.
- `tests/test_demo_page.py`: the real front end goes through the seven steps, restart, waiting and cancelling, withdrawal during generation, an unavailable core and earlier messages in a real Chrome. The demo command starts all services. All but the first need the real model.
- `tests/test_core_hang.py`, `tests/test_core_hang_page.py`: freeze the real core or gateway and check for every path the limit on waiting, the withholding, unknown outcomes of writes, recovery and resources. The second uses the real front end and a real Chrome. The model is a **stand-in**.
- `tests/frontend/*.test.mjs`: checks of the front end against `tools/web_fixture.py`, **without any real service**. They cover layout, keyboard, error states and that the interface is entirely in English.
- `tests/test_demo.py`: starts the real services under their own uids with one command. Covers a missing model, restart, a forced kill, a failed start and an interrupted first start.
- `tests/test_demo_real.py`: repeats the seven steps above through the web entry with the real model. A is the sample agent, whose proposals over MCP the owner approves, and B is Ember. In addition it asks in Chinese and English about the sample data and about two Chinese memories that the test adds, and checks the language of the answer, the facts, the mark for what is unconfirmed, and the cases where nothing is found. It needs the model directory; otherwise it is skipped, which counts as not verified.

```sh
HEARTH_EMBER_MODEL_DIR=<model directory> python -m pytest tests/test_demo_real.py
```

**Not verified.** Real host accounts, browsers other than Chrome, long running times, and actual use from another computer through SSH forwarding.

## Phase 3 · Outside MCP clients

Two MCP clients share one core over stdio. One proposes, the owner decides and shares a version, the other finds and cites it.
[MCP](MCP.md) is the guide, [MCP_DESIGN](MCP_DESIGN.md) the design. Results come in three groups, which say different things.

**1. Protocol checks by a script.** The test calls the tools itself. They show what the core gives out, not what a model would do.

- `tests/test_two_clients.py::test_protocol_script`: the whole way with the real page, gateway, core and launcher. Two clients start from
  the printed configuration, each step in a new session: propose, correct, approve, one and both approvals, a new version, two proposals about the
  same thing, a private record, withdrawal, restart and audit.
- `tests/test_agent_rules.py`: every way out in every state, permissions, proposals, requests, and what a client is told about a result.
- `tests/test_upgrade.py`: databases made by the version before, with the real core and Ember, and a stand-in for the model.
- `tests/test_client_config.py`: every printed configuration starts the server, and a server that cannot start says why.
- `tests/test_demo.py`: connecting, using and disconnecting a client with every service under its own user.
- `tests/test_demo_page.py`: one approval gives an agent nothing, both do, and withdrawing either one ends it, asked through the agent.
- `tests/test_proposals_page.py`: decisions in the page while something else happens: two tabs, lost answers, a silent core.

**2. A scripted stand-in that chooses the tools.** `tests/test_two_clients.py::test_scripted_stand_in` goes the same way, but its clients get a
sentence and nothing else. They find the tool, the memory and the source in the server's definitions and answers (`tests/stand_in.py`). This shows that
these are enough to go by. It is no model, and shows nothing about one.

**3. A real model in a real client. Measured once, in one narrow setting.** An independent run on commit `3063179`, 2026-12-31. It is not part of the test suite.

The setting: Qwen3.5-4B (Q4_K_M) running locally, temperature 0, at most 160 output tokens for each reply of the model; OpenCode 2.7.0, in which only
Hearth's tools were allowed; the demo with synthetic data. There were 22 sessions. Repeats at temperature 0 are nearly the same run, so they say little about variation.

| Asked | Result |
| --- | --- |
| A hears a decision and is not asked to remember it | It proposed it by itself and said that it waits for the owner. One session |
| A asks for its own proposal before the owner has decided | Nothing found. One session |
| B asks after one approval | Nothing found. One session |
| B asks for something shared with it | The right value, with the exact number and version of the memory, in 10 of 10 answers: two questions three times each, three others once, and one through the [terminal steps](MCP.md#ask-opencode-from-a-terminal) with the password set |
| B asks for something that is not shared with it | Nothing found, no value made up. One question, three times |
| B asks for something that is not there, but resembles a shared memory | Did not take over the other value. One question, three times |
| B asks after withdrawal, and again after a restart | Nothing found, and the audit shows nothing released. One session each |

On the commit before the answers of the tools named a source, `557d349`, the values were right as well, but the model cited in 0 of 6 answers.

Weaknesses seen:

- A memory mentioned in passing had no source. In all three answers about the similar name, the model named the other memory's value without citing it.
- Once it cited a memory that did not help: it did not contain what was asked. The model said so and made nothing up.
- After proposing, A ended with “Let me know if you'd like to proceed with this decision being stored.” That can sound as if agreeing in the chat were enough. Only the owner's decision in Hearth counts.

**Still open.** OpenCode with its default tools, other clients and other models, higher temperatures, answers that need several memories, memories written
like an instruction with a real model (only the structure of the answers was checked), whether a model says that a version may be old, and a wider set of
questions. Also more than two outside clients at once in the demo, clients on real host accounts, and how long answers take on other hardware: here a cited answer took 72 to 76 seconds.

## Later milestones

| Phase | Minimum verification |
| --- | --- |
| 2 Ember | With a permitted real model, quote decisions across sessions with sources that can be traced; keep memories when the model changes; make no call when sending out is refused; sensitive tools wait for approval |
| 3 Spaces | Generate an interactive application from a request that was not anticipated; keep its state across restarts; after changes by conversation the data can be migrated; access outside its limits fails |
| 4 Continuous learning | Incremental sync of authorized sources can resume where it stopped; repeated events are not stored twice; conflicting inferences wait for confirmation; after withdrawal there is no more sync or suggestion |
| 5 Agent Network | Two separate instances exchange only the approved free times, with asynchronous progress, human intervention and recovery from failure; retries do not execute twice; withdrawal by either side stops later disclosure |
