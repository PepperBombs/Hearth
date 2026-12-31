# Upgrading to Phase 3

Two rules changed for **every** agent, on every route: `hearth-mcp`, the launcher and the agent socket. There is no option to
keep the old behaviour. Why is in [decision 029](DECISIONS.md), the details are in [MCP_DESIGN](MCP_DESIGN.md#4-two-rules-for-every-agent).

## Who is affected

| Agent | What stops | What to do |
| --- | --- | --- |
| Every agent, Ember included | All earlier approvals to read or disclose end, once, during the upgrade. Until you approve again it gets no content | [Approve again](#let-an-agent-read-again) |
| Provider `none` or `unknown` | It cannot get content at all, not even with new approvals | Declare a recipient first |
| Wrote memories itself, with a write scope | `memory_add` and `memory_update` are refused with `propose_instead`, for any memory and any arguments | [Allow it to propose](#let-an-agent-propose) |
| Asked for access | `access_request` is refused, and requests that still wait cannot be approved any more | [Allow it to ask](#let-an-agent-ask-for-access), if you want that |

The earlier approvals do not say for which recipient you gave them, and nothing else shows it for certain. So they are not carried over.

Nothing is deleted. Memories with their history and status, sources, the audit, old grants and old requests stay as they are. An old grant
is listed with `ended_by: upgrade`. A claim that an agent wrote is still a claim by that agent, but only you can change it now. Old write
scopes stay in the database without effect. Previews that were open during the upgrade cannot be confirmed any more.

`hearth-owner agents` shows each agent's provider, its former write scopes and what it may do. `hearth-owner grants` shows for every grant
whether it gives access (`gives_access`), what is missing (`still_needed`) and what ended it (`ended_by`).

## Upgrade

Stop the core and Ember, then run `hearth-core migrate --data-dir <dir>`. The database is copied next to itself first. An older program refuses
the migrated database. Everything happens in one step: if it is interrupted, the old state is still there and you can run it again. Later
starts end nothing more. The copy holds the old grants, so do not put it back into service without the procedure in [SECURITY](SECURITY.md).

## Let an agent read again

Do this for each agent. For Ember the provider is already declared, so start with step 3 and use the purpose `ember chat`. On the page
“My Data” you can approve both from a memory.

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

One of the two alone gives nothing, and an old approval does not complete a new one.

## Old chats with Ember

Answers that used no memory, and everything you wrote, stay visible. An answer that used memories stays hidden for good, because nobody
can check any more what it rested on. New approvals do not bring it back: approve the memories again and ask again. Hidden answers are never
given to the model.

The upgrade itself erases no answer. The text of a hidden answer stays on disk in Ember's private store until one of its sources is
withdrawn, expires or is deleted, or until you delete the chat. Something you had withdrawn before the upgrade, while Ember was off, counts as
well: Ember erases the answer the first time it checks, even if you have approved the memory again. You can bring that about yourself by revoking
the old grant, although the upgrade has already ended it.

If you name another provider for Ember, its hidden answers are erased as well. The exception is an Ember that had no provider before the
upgrade: you have to name one now, and naming the first erases nothing.

There is no way to view or export a hidden answer.

## Let an agent ask for access

`hearth-owner agent-requesting <agent> --allow`. No agent can leave a request with you before that. Asking never gives access.

## Let an agent propose

`hearth-owner agent-proposing <agent> --scope <scope> --allow`. A former write scope does not count as this permission. The agent then uses
`memory_propose` and `memory_propose_update`. Nothing becomes a memory until you approve it.

`agent-add` has no `--write-scope` any more, so a script that uses it stops with an error. Use `--propose-scope`.
