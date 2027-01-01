# Connect your own MCP client

2026-12-31 · Guide for Phase 3. **Synthetic data only.** Why it is built this way is in [MCP_DESIGN](MCP_DESIGN.md).

An MCP client such as Claude Code can look up what you have shared with it in Hearth, and propose something to remember. You decide what is
remembered and who may see it.

## Before you start

- **Programs under your account can start the launcher for any agent, or for you as the owner.** Hearth keeps agents apart from each other's
  credentials, but a client that can run commands as you can do what you can do. Use only clients you would let use your account.
- **What a client reads, it has.** It may send it to its model's provider and keep it in its history. Withdrawing access stops the next read.
  It takes nothing back.
- **Hearth cannot check which model is behind a client.** You declare it. If you switch the client to another provider, declare that too.
- **The demo has room for two clients, and its sample agent has one of the places.** For two clients of your own, first run
  `./hearth-demo disconnect notes-agent`. That ends the sample agent for good. Its memories stay.
- Whether a model uses Hearth at a good moment is up to the model and the client. Nothing here makes it happen by itself.

There are two ways to run Hearth. Use the demo unless you have a reason not to.

| | [The demo](#connect-to-the-demo) | [The core alone](#connect-to-the-core-alone) |
| --- | --- | --- |
| Agents have users of their own | Yes | No: every program of yours can read the database |
| Page for reviewing and sharing | Yes | No, only `hearth-owner` |

## Connect to the demo

Run these in the repository. The first time, make the environment that `./hearth-demo` needs:

```sh
python3.11 -m venv .venv && .venv/bin/pip install -e .
```

With a data directory of your own, put `--home <directory>` before the command each time, as in [DEMO](DEMO.md).

1. Start the demo: `./hearth-demo start`
2. Register the client. The name is yours to choose and cannot be used again later.

   ```sh
   ./hearth-demo connect laptop --provider provider:example --purpose "project work" --propose-scope project:demo
   ```

   - `--provider`: who receives what the client reads, such as the company behind its model. With `none` it can propose but never read.
   - `--purpose`: what it reads for. Your approvals name it.
   - `--propose-scope`: where it may propose. Leave it out for a client that only reads. Repeat it for more scopes.
   - `--may-request-access`: lets it ask you for access. Off unless you say so.

   The credential goes straight into a private file of the agent's own user. It is not shown, and no client needs it.
3. Print the configuration for your client, and put it where the [table](#clients) says:

   ```sh
   ./hearth-demo client-config laptop --client claude-code
   ```

4. Start the client again. It should show `hearth` as connected.

The client can now propose, but it sees nothing until you share something.

### Try it with two clients

Connect a second client, without `--propose-scope`. Then:

1. Ask the first client to remember a decision. It can only propose it, and neither client finds it.
2. Open “My Data” on the page, then “Proposals”. Choose “Correct first”, change the text, and approve it. It is a memory now, shared with nobody.
3. Choose “Share this version with an agent” and the second client. Hearth asks for two approvals. After the first one the client still gets nothing.
4. Start a new session of the second client and ask about it. It should name the source, which is the memory's number and version 1.
5. Edit the memory. The second client keeps version 1, and is not told that there is a newer one.
6. Choose “Stop sharing the old one”. The next question finds nothing, also after a restart of Hearth.

“Activity” shows who read which version. Whether the clients ask Hearth at the right moment is up to their models.

## Share one memory

On the page: open the memory and choose “Share”. The same in a terminal:

Reading and passing on are two approvals, and a client needs **both**: `read` for the agent and `disclose` for its provider. Each is for one
version, some fields, one purpose and a time. An approval for version 1 does not cover version 2.

`./hearth-demo owner` is your own command. It shows exactly what you approve and waits for the word `approve`:

```sh
./hearth-demo owner agents                              # the agent's id
./hearth-demo owner memory-search --query "storage"     # the memory's id and version
./hearth-demo owner grant-approve --agent <agent> --memory <memory> --version 1 --field title --field body \
  --purpose "project work" --action read --recipient agent:<agent> --expires-in 86400
./hearth-demo owner grant-approve --agent <agent> --memory <memory> --version 1 --field title --field body \
  --purpose "project work" --action disclose --recipient provider:example --expires-in 86400
```

`./hearth-demo owner grants` says of each approval whether it gives access now, and what is missing if not.

## Decide about a proposal

On the page they are under “Proposals”. The list is read again when you open it or choose “Reload”, not by itself.

A proposal is not a memory. No agent finds it, and it does not become one by waiting. At most 50 of one agent can wait.

```sh
./hearth-demo owner proposals
./hearth-demo owner proposal-show <proposal>
./hearth-demo owner proposal-approve <proposal>          # as it is
./hearth-demo owner proposal-approve <proposal> --title "New title" --body-file /tmp/correction.txt   # corrected
./hearth-demo owner proposal-reject <proposal>
```

`--kind`, `--title` and `--body-file` correct a proposal while approving it, as “Correct first” does on the page. **What you do not name stays as it
was proposed.** If you correct only the body, a title that still says the old thing stays, so check both. `your_changes` shows what you change
before you type `approve`.

The file is UTF-8 text. In the demo your command runs as another user, the demo's owner, who must be able to read it: give the full path, let others read
the file (`chmod 644`) and enter every directory above it. A file in a private home directory does not work. Do not open your home for this. Put
the file elsewhere, and delete it afterwards. If it cannot be read, the command ends with `PermissionError` and approves nothing.

The review shows a newer version, a memory with the same title and other waiting proposals. Nothing is resolved for you. If you correct the
text, it is yours, and its origin still names the proposal. Approving a proposal shares it with nobody, not even with the agent that made it.

## Clients

The configuration names a program and files, never a credential. It lets the client start Hearth, so only you should be able to write that file.

| `--client` | Where it goes | Checked |
| --- | --- | --- |
| `claude-code` | `.mcp.json` in a project, which Claude Code asks you to approve. For all projects: `claude mcp add-json --scope user hearth '<the object inside mcpServers>'` | Tried with 2.1.358, `add-json`: it connects. No login and no model |
| `opencode` | `opencode.json` in a project or `~/.config/opencode/`. The form is that of version 2 | Tried with 2.7.0: it connects. Also tried with one small local model and only Hearth's tools allowed, see below |
| `codex` | `~/.codex/config.toml` | 0.180.0 reads the entry. It was **not** seen to connect |
| `claude-desktop` | `claude_desktop_config.json` | From its documentation only |
| `cursor` | `~/.cursor/mcp.json`, or `.cursor/mcp.json` in a project | From its documentation only |
| `copilot` | `~/.copilot/mcp-config.json`, for Copilot in VS Code | From its documentation only |
| `generic` | Any client with `mcpServers` | Tried with MCP Inspector 2.21.0: it listed the tools, proposed, searched and read |

Every try used a temporary home. Only in OpenCode did a model choose the tools: Qwen3.5-4B, with few questions and synthetic data. What it did well and badly,
and what is still open, is in the [roadmap](ROADMAP.md#phase-3--outside-mcp-clients). It says nothing about other clients or models.

Limits that come from the client, as documented on 2026-12-31:

- Starting takes about three seconds with the demo. Claude Code allows 30 seconds, Codex 10 (`startup_timeout_sec`) and OpenCode 30. OpenCode
  does not hold up a question for more than 2 seconds, so the first one may go without Hearth.
- **With `opencode run --standalone` the first question went without Hearth's tools every time it was tried.** The way around is
  [below](#ask-opencode-from-a-terminal): start OpenCode first, wait until `hearth` is connected, and then ask.
- Codex asks servers to put the most important guidance into the first 512 characters of their instructions. Hearth's rules about searching
  and citing are there.
- Claude Code finds tools by searching for them, and OpenCode groups them in its Code Mode. The model may then not see Hearth's tools at first.
  OpenCode with its default tools was not tried with a model.
- Claude Code does not start a server again by itself during a session. Choose **Reconnect** under `/mcp`.
- Clients read the list of tools when they connect. After you change what an agent may do, reconnect it. The core applies the change at once.

### Ask OpenCode from a terminal

Tried with OpenCode 2.7.0, in bash. Use two terminals, both in the project directory with your `opencode.json`.

1. In the first, start the server and leave it running. It prints its address and a **server password**.

   ```sh
   opencode serve
   ```

2. In the second, enter this line, then paste the password and press Enter. Nothing is shown. Do not write the password into a command: it would be in
   your shell's history, and other users could see it in the list of processes.

   ```sh
   read -rs OPENCODE_PASSWORD && export OPENCODE_PASSWORD
   ```

3. Repeat this with the address from step 1 until it says `hearth  connected`. At first it says that no server is configured, or `pending`. Without
   the password it fails with `Authentication required`.

   ```sh
   opencode mcp list --server http://127.0.0.1:4096
   ```

4. Ask:

   ```sh
   opencode run --server http://127.0.0.1:4096 "What did we decide about the storage?"
   ```

5. When you are done, enter `unset OPENCODE_PASSWORD` in the second terminal and press Ctrl-C in the first.

Documentation used: [Claude Code](https://code.claude.com/docs/en/mcp), [Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers),
[Codex](https://developers.openai.com/codex/mcp), [Cursor](https://cursor.com/docs/mcp),
[OpenCode](https://opencode.ai/docs/mcp-servers/), [VS Code](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration).

## What a client can do

| Tool | When it is there | What it does |
| --- | --- | --- |
| `memory_search`, `memory_list`, `memory_get` | Always | Only what is shared with this agent. Every answer with content gives the source of each memory, its number and version, and asks to name it in the reply. It also says that Hearth does not tell whether a newer version exists |
| `memory_propose`, `memory_propose_update` | With permission to propose | Leaves a proposal. The answer says that it waits for you and is not remembered yet, and nothing about other memories |
| `access_request` | With permission to ask | Leaves a request for you. It says nothing about whether the memory exists |

There is no tool that approves, shares or changes a memory. A client gets the same answer for a memory that is not shared and for one that does
not exist.

## Life of a connection

| You want to | Do | What happens |
| --- | --- | --- |
| Stop sharing one memory | `owner grant-revoke <grant>`, or “Stop sharing” on the page | The next read is refused, in open sessions too |
| Stop proposals | `owner agent-proposing <agent> --scope <scope> --withdraw` | At once. What already waits stays waiting |
| Stop requests | `owner agent-requesting <agent> --withdraw` | The same |
| Name another provider | `owner provider-add <provider>`, then `owner agent-provider <agent> <provider>` | All access ends. Approve both again |
| End a client for good | `disconnect <name>` | Its credential is deleted, its access ends, its place is free. Then remove it from the client's configuration |
| Stop everything | `./hearth-demo stop` | Connected clients lose the server. Reconnect after the next start |

**Withdrawal stops new access only.** What a client already received stays in its conversation, its history and with its provider. Delete it
there if you can.

`./hearth-demo owner audit` lists every read, refusal and decision, without contents, queries or credentials.

## Connect to the core alone

Everything runs as your own user here, so agents are not kept apart. Start the core as in the [README](../README.md#try-the-core-alone). Then, in a
terminal with the environment enabled and the owner's two variables set:

```sh
hearth-owner purpose-add "project work"
hearth-owner provider-add provider:example
hearth-owner agent-add --name laptop --provider provider:example --purpose "project work" \
  --propose-scope project:demo --credential-out ~/hearth-demo/laptop.credential
hearth-mcp config --client claude-code --socket ~/hearth-demo/run/agent/agent.sock \
  --credential-file ~/hearth-demo/laptop.credential
```

The credential file is new, belongs to you and has mode 0600. The configuration contains its path only. Each agent needs its own. Never give a
client the owner's credential. To replace a credential, use `hearth-owner agent-rotate`; to end an agent, `hearth-owner agent-disable`.

The three settings are always listed:

| Setting | Meaning |
| --- | --- |
| `HEARTH_AGENT_SOCKET` | The core's socket for agents |
| `HEARTH_AGENT_CREDENTIAL_FILE` | The private file of this one agent |
| `HEARTH_CORE_UID` | The user the core must run as. If somebody else listens on the socket, the credential is not sent. Without it, that is the user of `hearth-mcp` |

## If it does not work

If Hearth cannot start for a client, the client gets the reason as an error, and it is on stderr as well.

| Message | What to do |
| --- | --- |
| `the demo is not running` | `./hearth-demo start`, then reconnect the client |
| `no active agent has this name` | It was disconnected, or the name or `--home` is wrong. See `./hearth-demo owner agents` |
| `unavailable` | The core does not answer. Start it, then reconnect |
| `unauthenticated` | The credential was replaced, or the agent was disabled |
| `credential file must be a private regular file (0600)` | `chmod 600` the file, and make sure it is not a link |
| `HEARTH_CORE_UID does not name the user the core runs as`, or `is not set, and the core runs as another user` | Print the configuration again. If it is right, something else listens on this socket |
| Only “connection closed” or “failed” | Run the configuration's command in a terminal and read what it prints. Ctrl-C ends it |

If it is connected but finds nothing:

- `gives_access` in `owner grants` is `false`: `still_needed` names what is missing, most often the second approval.
- The purpose of the approval is not that of the agent. They have to be the same.
- The approval has expired, or it is for another version.
- After the upgrade to Phase 3, every approval has to be given once more. See [UPGRADE](UPGRADE.md).
