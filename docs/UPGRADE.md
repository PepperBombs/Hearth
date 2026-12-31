# Upgrading to Phase 3

Two rules changed for **every** agent, on every route: `hearth-mcp`, the launcher and the agent socket. There is no option to
keep the old behaviour. Why is in [decision 029](DECISIONS.md), the details are in [MCP_DESIGN](MCP_DESIGN.md#4-two-rules-for-every-agent).

## Who is affected

| Agent | What stops | What to do |
| --- | --- | --- |
| Provider `none` or `unknown` | It gets no content any more, whatever was approved. Searches are empty, `memory_get` answers `not_found` | [Declare a recipient and approve again](#let-an-agent-read-again) |
| Declared provider, read and disclose both approved (Ember) | Nothing | Nothing |
| Declared provider, only one of the two approved | Nothing new. It got no content before either | Approve the missing one if it should read |
| Wrote memories itself, with a write scope | `memory_add` and `memory_update` are refused with `propose_instead`, for any memory and any arguments | [Allow it to propose](#let-an-agent-propose) |

Memories with their history and status, the audit and all grant rows stay as they are. A claim that an agent wrote is still a
claim by that agent. Only you can change it now. Old write scopes stay in the database without effect.

`hearth-owner agents` shows each agent's provider, its former write scopes and where it may propose. `hearth-owner grants` shows for
every grant whether it gives access (`gives_access`) and what is missing (`still_needed`).

## Upgrade

Stop the core, then run `hearth-core migrate --data-dir <dir>`. The database is copied next to itself first. An older program refuses
the migrated database. The copy holds the old grants, so do not put it back into service without the procedure in [SECURITY](SECURITY.md).

## Let an agent read again

1. `hearth-owner provider-add provider:<name>`, unless it is registered already. The name says who receives what the agent reads. It is your
   own statement, and Hearth cannot check it.
2. `hearth-owner agent-provider <agent> provider:<name>`. This ends every earlier grant of the agent for good. Declaring alone never gives access.
3. Approve **both** for each version it should see:

   ```sh
   hearth-owner grant-approve --agent <agent> --memory <id> --version <n> --field title --field body \
     --purpose "<purpose>" --expires-in 86400
   hearth-owner grant-approve --agent <agent> --memory <id> --version <n> --field title --field body \
     --purpose "<purpose>" --expires-in 86400 --action disclose --recipient provider:<name>
   ```

The agent keeps its credential.

## Let an agent propose

`hearth-owner agent-proposing <agent> --scope <scope> --allow`. A former write scope does not count as this permission. The agent then uses
`memory_propose` and `memory_propose_update`. Nothing becomes a memory until you approve it.

`agent-add` has no `--write-scope` any more, so a script that uses it stops with an error. Use `--propose-scope`.
