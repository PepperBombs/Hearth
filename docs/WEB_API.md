# Local web interface contract · version 1

2026-12-30 · Interface specification that the front end and the gateway both follow. Parts marked “settled” only get compatible additions; other changes have to be agreed with those who use them first. For what is implemented and verified see [roadmap](ROADMAP.md) and [security boundaries](SECURITY.md). The protocol between the gateway and the Ember service is in `docs/EMBER_IPC.md`.

## Differences from earlier agreements

The real model of the core differs from earlier verbal agreements as follows. This document is authoritative.

| Earlier agreement | In fact | What the front end has to do |
| --- | --- | --- |
| The statuses are exactly `claim`, `user_confirmed` and `unverified_import` | The core has five: `agent_claim`, `inference`, `user_confirmed`, `disputed`, `unverified_import` | The `claim` of the agreement is `agent_claim`. `disputed` must not be shown as an ordinary statement. For historical versions, also look at `superseded_by` |
| Approving needs only `POST .../approve` | The core binds the approval to what the owner saw | First get `GET /grant-requests/{id}`, show it, then send its `proposal` and `digest` back unchanged |
| `/grant-requests` lists all requests | The core lists only those not yet decided | For decided requests see `/grants` and `/audit` |
| A grant is only active or revoked | `active`, `revoked`, `imported_inactive`. An expired grant is still `active` | Show the `effective_state` that the gateway adds |
| Confirming applies to a memory | The core confirms one particular version | Send the `version` the user is looking at when confirming |
| Creating and deleting depend on the core | The owner channel supports both | `POST /memories` and `DELETE /memories/{id}` are available; deletion cannot be undone |

## Service and address

- One process provides both the static files and the interface, at `http://127.0.0.1:8790`; the port can be configured. It binds only to the loopback address and refuses other addresses.
- The interface is under `/api/v1`; this prefix is left out below. Other paths are static files in the `web/` directory, and `/` is `web/index.html`.
- `Host` is accepted only as `127.0.0.1:<port>` or `localhost:<port>`. The two do not share sessions, so always using `127.0.0.1` is recommended.
- To view it from another computer, forward the same port: `ssh -N -L 127.0.0.1:8790:127.0.0.1:8790 <host>`, then open `http://127.0.0.1:8790` there. With different ports `Host` does not match and is refused.

## Front-end files

- They are all in `web/` in the root of the repository: `index.html`, CSS, JS modules and images that can be used directly. There is no build step and no access to external networks.
- Only these extensions are served: `.html .css .js .mjs .json .svg .png .jpg .webp .ico .woff2 .webmanifest`. Files starting with a dot, links and directory listings all return 404.
- There is no SPA fallback. Unknown paths return 404; routing within the page uses `#`.
- All responses carry the following CSP, which the front end cannot loosen:

```text
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self';
font-src 'self'; connect-src 'self'; manifest-src 'self'; form-action 'self';
base-uri 'none'; frame-ancestors 'none';
require-trusted-types-for 'script'; trusted-types 'none'
```

Inline scripts, `onclick=` attributes, `style=` attributes, `<style>`, `data:` images and `eval` therefore cannot be used, nor can strings be assigned to `innerHTML`. Use `textContent`, `createElement` and `element.style.x = …`. The text and titles of memories and the model's output are always untrusted text and are not executed as HTML or Markdown.

- Neither the sign-in code nor the content of memories is written to `localStorage`, `sessionStorage`, `IndexedDB`, the URL or the console. `csrf_token` is kept only in `sessionStorage` and in memory; for the reason see “Session”.

## Session

The start command shows a one-time sign-in code in the terminal, in the form `7K3M-Q2XW-9FHT-4B6N-RC8D`. It is valid for 10 minutes and expires once used; issuing a new code invalidates the old one. The user types it into the page, and the front end submits it by POST. Case, spaces and hyphens do not matter. The sign-in code does not appear in the URL, and the front end does not read it from the URL either.

Signing in gives two secrets, and **both are required**:

- A cookie, `HttpOnly; SameSite=Strict; Path=/`, which scripts cannot read and the browser attaches automatically.
- `csrf_token`, given only in the response of `POST /session`. The front end stores it in `sessionStorage` and sends `X-Hearth-CSRF: <csrf_token>` on **every request** to `/api/v1`, including reads and streamed sending. Only `POST /session` does not need it.

Two are needed because browser cookies do not distinguish ports: when the user opens a page on another port of this machine, that service receives Hearth's cookie too. `sessionStorage` is isolated by port, so that service cannot get the token, and with the cookie alone it can neither read any data nor obtain the token.

The front end has only one rule: **on any 401 `unauthenticated`, clear the stored token and show the sign-in code page**, without retrying. Clear it after signing out as well.

Reloading the page has no effect on this. A new tab has no token and needs a new sign-in code. The launcher has a separate command that issues one without a restart, and issuing one does not affect existing sessions. After signing in, the new tab joins the same session and the original tab keeps working; signing out in any tab signs out all of them. A session can have at most 16 tabs.

A session ends after 2 hours without activity or 12 hours after signing in. Sessions exist only in the memory of the gateway. **All of them end when the gateway restarts**, and signing in again needs a new sign-in code.

`GET /session` does not require being signed in. Call it first when the page loads, with the header if a token is stored. Without a session, or if one of the two secrets is missing, the answer is:

```json
{"authenticated": false, "csrf_token": null, "expires_at": null, "dev_fixture": false}
```

`POST /session`, with the request `{"code": "7K3M-Q2XW-9FHT-4B6N-RC8D"}`, returns 200 on success:

```json
{
  "authenticated": true,
  "csrf_token": "p3Jx…43 characters",
  "expires_at": "2026-12-31T08:00:00.000000Z",
  "dev_fixture": false
}
```

When both secrets are valid, `GET /session` returns the same content, and `csrf_token` is the one sent with the request.

A sign-in code that is wrong, expired or used returns 401 `login_code_rejected`, without distinguishing the reason. `DELETE /session` signs out and returns 204.

`expires_at` is the moment when 12 hours are over; inactivity may end the session earlier.

## General rules

- A request body is a JSON object, `Content-Type: application/json`, of at most 512 KiB. A `POST` without content also sends `{}`. Extra fields and query parameters are refused.
- Responses are JSON with field names in snake_case. Times are ISO 8601 in UTC, for example `2026-12-30T20:00:00.000000Z`. `occurred_at` is an exception: it keeps the time zone the author wrote.
- Except for `GET /session` and `POST /session`, all interfaces need a session. Reading needs one too, because other users on this machine can connect to the loopback port.
- There is no CORS. Cross-site requests are always refused. All responses carry `Cache-Control: no-store`.
- Unknown additional fields and enumeration values added in the future should be tolerated and shown as ordinary text.

### Paging

Lists return `{"items": [...], "next_cursor": null}`. If there is a next page, `next_cursor` is an opaque string: put it into `?cursor=` unchanged and keep the same filters. `limit` is 50 by default and at most 100; for `/audit` at most 200. Each page is a separate read, so changes in between can cause omissions or duplicates.

With filters, a page may have fewer items than `limit`, or even none, while `next_cursor` is not empty. Then go on to the next page.

### Errors

```json
{"error": {"code": "version_conflict", "message": "The expected version is not current. Nothing was changed."}}
```

The interface decides only by `code`. `message` is a fixed English explanation without any data, and is not shown to the user directly.

| HTTP | `code` | Meaning and handling |
| --- | --- | --- |
| 400 | `invalid_request` | The parameters or the request body break the rules; change them and try again |
| 400 | `host_rejected` | `Host` is not in the allowlist, most likely because the forwarded port is different |
| 401 | `unauthenticated` | No session, the session has ended, or the cookie or the token is missing. Clear the token and show the sign-in code page |
| 401 | `login_code_rejected` | The sign-in code is invalid; occurs only for `POST /session` |
| 403 | `origin_rejected` | Not a same-origin request |
| 403 | `forbidden` | The core does not allow this operation |
| 404 | `not_found` | Does not exist, or was deleted or already decided |
| 405 | `method_not_allowed` | The path does not support this method |
| 409 | `version_conflict` | `expected_version` is no longer the current version; nothing was changed. Get the new version and let the user compare |
| 409 | `conflict` | Conflicts with the present state; nothing was changed. For an approval it means that the content changed after the preview: get a new preview and confirm again |
| 409 | `conversation_busy` | A turn is in progress in this conversation |
| 409 | `already_decided` | The proposal has been decided meanwhile. Load it again |
| 409 | `recipient_not_declared` | The agent has no declared recipient, so nothing can be approved for it |
| 409 | `request_outdated` | The agent has to ask again, see `cannot_approve`. Only deny it |
| 413 | `body_too_large` | The request body is too large |
| 415 | `unsupported_media_type` | `Content-Type` is not JSON |
| 429 | `limit_exceeded` | A limit was reached; nothing was changed |
| 500 | `internal_error` | An error in the gateway or the core |
| 503 | `core_unavailable` | The core is not running, did not answer or refused by itself. Memories and grants are both out of service. For a write request, **it was definitely not carried out** |
| 503 | `ember_unavailable` | The Ember service is unavailable. Everything else works as usual |
| 503 | `model_unavailable` | Ember is running, but no local model is available. Earlier conversations can still be read |
| 504 | `outcome_unknown` | The write was sent but no result came back. It may have been carried out, or may be carried out later. **Do not retry automatically**; read again and let the user decide |

## Status

`GET /status` can be polled about every 15 seconds:

```json
{
  "dev_fixture": false,
  "core": {"state": "ok", "mode": "separated", "agents_isolated_from_each_other": true},
  "ember": {"state": "ok"},
  "model": {"state": "ok", "name": "example-model-q4"}
}
```

- `core.state`: `ok`, `unavailable`. If unavailable, `mode` and `agents_isolated_from_each_other` are `null`.
- `ember.state`: `ok`, `unavailable`.
- `model.state`: `ok`, `loading`, `missing` (no model file), `unavailable`, `unknown` (Ember is unavailable, so there is no way to know). `name` may be `null`.

This interface returns 200 even if the core is unavailable. It really asks every time whether the core is running, and writes no audit record. If the core or Ember hangs, it returns after about 10 seconds at the latest, and does not occupy the threads of other requests.

## Limits on waiting

When the core hangs, every request ends within a limited time; none waits forever. For the basis see [decision 026](DECISIONS.md).

| Request | The core is not running | Longest time of the gateway |
| --- | --- | --- |
| Read | About 3 seconds; about 6 seconds if it stops during the request | About 25 seconds; about 33 seconds for reading a conversation |
| Write | About 3 seconds, `core_unavailable`; if already sent, about 6 seconds, `outcome_unknown` | About 57 seconds |
| `GET /status` | About 3 seconds | About 10 seconds |
| Sending a message, until the first event | About 3 seconds, `core_unavailable`; the message is not stored | About 23 seconds |
| Event stream | Ends within about 6 seconds with the withheld marker or `error` | No limit on the total duration; at least one keep-alive comment line every 15 seconds |

- The front end needs longer limits of its own: 40 seconds for reads, 65 seconds for writes, 15 seconds for status and signing in, 30 seconds from sending a message to the response headers, and 45 seconds of silence on the event stream. A write that exceeds its limit is treated as `outcome_unknown`.
- **Do not judge the event stream by its total duration.** The model may write for more than a minute; as long as keep-alive comments arrive, everything is fine.
- The results of requests that timed out, were replaced or were cancelled are always discarded.
- After the core recovers, the same session remains valid. Reading again is enough; there is no need to sign in again.
- If Ember received a request to create or delete a conversation or to send a message, but did not reply, 504 `outcome_unknown` is returned.

## Memories

### Object

```json
{
  "memory_id": "mem_0123456789abcdef0123456789abcdef",
  "version": 2,
  "current_version": 2,
  "scope": "project:demo",
  "kind": "decision",
  "title": "Storage plan",
  "body": "Project decision: use local storage",
  "evidence": "Minutes of the discussion on 2026-12-30 (synthetic)",
  "occurred_at": "2026-12-30T10:00:00+08:00",
  "author": {"kind": "agent", "id": "agt_0123456789abcdef0123456789abcdef", "name": "agent-a"},
  "status": "agent_claim",
  "superseded_by": null,
  "created_at": "2026-12-30T20:00:00.000000Z"
}
```

- `status`: `agent_claim` (said by an agent), `inference`, `user_confirmed`, `disputed` (the owner considers it wrong), `unverified_import` (imported, not verified).
- If `superseded_by` is not `null`, this version was replaced by that one.
- `kind`: `event`, `fact`, `preference`, `decision`, `relation`, `project_context`, `goal`, `working`.
- `author.kind`: `owner`, `agent`, `import`. Only agents have a `name`, which is `null` if it cannot be found.
- `evidence` and `occurred_at` may be `null`.
- **To do**: the core accepts a wider range of `occurred_at` than browsers can parse. The page shows a value it cannot parse as it is. Unifying the validation in the core or specifying the format is left for later; the core is not changed in this round.

### Interfaces

`GET /memories?q=&status=&scope=&kind=&limit=&cursor=`: the current version of each memory, newest first. `q` has at most 200 characters. Words separated by spaces must all appear in the title or the text; Chinese words of one or two characters are supported. List items have no `body`, `evidence` or `occurred_at`, but a `snippet` (the original text near the match or from the beginning, about 80 characters):

```json
{
  "items": [{
    "memory_id": "mem_0123456789abcdef0123456789abcdef", "version": 2, "current_version": 2,
    "scope": "project:demo", "kind": "decision", "title": "Storage plan",
    "snippet": "Project decision: use local storage",
    "author": {"kind": "agent", "id": "agt_0123456789abcdef0123456789abcdef", "name": "agent-a"},
    "status": "agent_claim", "superseded_by": null, "created_at": "2026-12-30T20:00:00.000000Z"
  }],
  "next_cursor": null
}
```

`GET /scopes`: `{"items": [{"scope": "project:demo", "count": 3}], "next_cursor": null}`, for filtering.

`GET /memories/{id}`: the full object. Add `?version=1` for an old version.

`GET /memories/{id}/versions`: a list of full objects, oldest first, with paging. An old version the user confirmed may exist alongside a newer claim by an agent, and both must be visible.

`POST /memories`: creates a memory; what the owner writes is `user_confirmed` right away. Returns 201 and the full object. `evidence` and `occurred_at` can be left out. `scope` consists of lowercase letters, digits and `: _ / -`, with at most 100 characters. `title` has at most 200 characters, `body` at most 65536 and `evidence` at most 2000.

```json
{"scope": "project:demo", "kind": "fact", "title": "Title", "body": "Text"}
```

`PATCH /memories/{id}`: makes a new version. Give only the fields to change; the others keep the content of `expected_version`. Setting `evidence` or `occurred_at` to `null` clears it. `scope` cannot be changed. At least one field is required. Returns the full object of the new version, with status `user_confirmed`. Old grants still apply only to the old version and do not extend to the new one.

**Editing does not stop grants for the old version.** An agent with permission can still read the old content, and Ember goes on answering from the old text, until the grant expires or is withdrawn. After a successful edit, the interface should therefore get `GET /grants?memory_id=…&effective_state=active`, list the grants whose `version` is lower than the new one, and offer “withdraw” and “share the new version instead” (preview and approve again for the new version, then withdraw the old one).

```json
{"expected_version": 2, "body": "Project decision: use encrypted local storage"}
```

`POST /memories/{id}/confirm` and `POST /memories/{id}/dispute`: the request is `{"version": 2}`, and the full object of that version is returned. Confirming is not sharing and creates no grant.

`DELETE /memories/{id}`: returns 204. The text, history and sources are cleared immediately and the related grants are disabled. This **cannot be undone**. Before confirming, the affected grants can be listed with `GET /grants?memory_id=…`.

## Grants

`GET /grants?effective_state=&memory_id=&agent_id=&limit=&cursor=`, newest first:

```json
{
  "items": [{
    "grant_id": "grt_0123456789abcdef0123456789abcdef",
    "agent_id": "agt_0123456789abcdef0123456789abcdef",
    "agent_name": "ember",
    "memory_id": "mem_0123456789abcdef0123456789abcdef",
    "memory_title": "Storage plan",
    "version": 1,
    "scope": "project:demo",
    "fields": ["title", "body"],
    "purpose": "ember chat",
    "action": "read",
    "recipient": "agent:agt_0123456789abcdef0123456789abcdef",
    "recipient_name": "ember",
    "not_before": "2026-12-30T20:00:00.000000Z",
    "expires_at": "2026-12-31T20:00:00.000000Z",
    "state": "active",
    "effective_state": "active",
    "created_at": "2026-12-30T20:00:00.000000Z",
    "approved_at": "2026-12-30T20:00:00.000000Z",
    "revoked_at": null
  }],
  "next_cursor": null
}
```

- `state` is the value stored by the core. `effective_state` is for display: `active`, `expired`, `revoked`, `imported_inactive` (came with an import, was never approved here, has no effect). The real decision is always made in the core.
- `action`: `read` only lets the agent read for itself. `disclose` lets it give the fields to `recipient`, for example the model behind it. For an agent to read content, both are needed.
- `recipient` is `agent:<id>` or `provider:<name>`. `recipient_name` is a name that can be shown.
- `memory_title` is the title of the current version of the memory, or `null` if it was deleted.
- `fields` are taken from `title`, `body`, `kind`, `assertion_status`, `evidence`, `occurred_at`, `author`.

`POST /grants/{id}/revoke`, with the request `{}`, returns the latest object of the grant. When it returns, the withdrawal is on disk, and nothing more is delivered afterwards. Withdrawing again does no harm. A withdrawal cannot be undone, and it cannot take back content already delivered either.

`GET /agents`:

```json
{
  "items": [{
    "agent_id": "agt_0123456789abcdef0123456789abcdef", "name": "ember", "status": "active",
    "model_provider": "provider:local-model", "is_ember": true, "purpose": "ember chat"
  }],
  "next_cursor": null
}
```

`status` is `active` or `disabled`. `model_provider` is `none`, `unknown` or `provider:<name>`. `purpose` is the purpose the agent states when it reads, or `null` if it is not set. For the other fields see [Agents and proposals](#agents-and-proposals).

### Sharing on the owner's initiative

Ember does not know, and must not learn, whether memories it has no permission for exist, so it usually cannot make the right request. The owner can start from a memory and create the grants. Each grant is previewed and approved separately.

`POST /grants/preview` changes nothing. It returns the same `preview` object as for an access request, with `access_request_id` set to `null`:

```json
{
  "agent_id": "agt_0123456789abcdef0123456789abcdef",
  "memory_id": "mem_0123456789abcdef0123456789abcdef",
  "version": 1,
  "fields": ["title", "body"],
  "purpose": "ember chat",
  "action": "read",
  "duration_seconds": 86400
}
```

- `purpose` must be exactly the one the agent states when it reads, otherwise the grant has no effect. For Ember, use the value given by `GET /agents`. A purpose that was never registered returns 404 `not_found`.
- `recipient` must be given if `action` is `disclose`, and not if it is `read`.
- `duration_seconds` is 1 to 31622400 (366 days).

`POST /grants`: send the `proposal` and `digest` of the preview back unchanged. Returns 201 and `{"grant_id": "grt_…", "state": "active"}`. If the content changed after the preview, 409 `conflict` is returned.

For Ember to be able to use a memory, two grants are needed: one with `action` `read`, and one with `action` `disclose` and its `model_provider` as `recipient`. `fields`, `version` and `purpose` should be the same. The interface may show both previews side by side on one screen, but must let the user see both recipients clearly and call `POST /grants` twice, separately. After the first is approved, the `digest` of the second preview may become invalid and return 409, so **get the preview of the next one only after approving the first**. With only one of them approved, Ember cannot read the content. `fields` must contain at least `title`, `body` and `assertion_status` for Ember to show the title and status of the source.

## Access requests

`GET /grant-requests`: requests not yet decided, oldest first. They contain no memory content.

```json
{
  "items": [{
    "access_request_id": "acc_0123456789abcdef0123456789abcdef",
    "agent_id": "agt_0123456789abcdef0123456789abcdef",
    "agent_name": "ember",
    "memory_id": "mem_0123456789abcdef0123456789abcdef",
    "version": 1,
    "fields": ["title", "body"],
    "purpose": "ember chat",
    "action": "read",
    "recipient": "agent:agt_0123456789abcdef0123456789abcdef",
    "recipient_name": "ember",
    "duration_seconds": 3600,
    "state": "pending",
    "created_at": "2026-12-30T20:00:00.000000Z"
  }],
  "next_cursor": null
}
```

`GET /grant-requests/{id}`: the fields above, plus `preview`. Before approving, the user must see the recipient, the content of the fields, the purpose and the expiry in it.

```json
{
  "access_request_id": "acc_0123456789abcdef0123456789abcdef",
  "…": "other fields as above",
  "preview": {
    "proposal": {
      "agent_id": "agt_…", "memory_id": "mem_…", "version": 1, "fields": ["title", "body"],
      "purpose": "ember chat", "action": "read", "recipient": "agent:agt_…",
      "not_before": "2026-12-30T20:00:00.000000Z", "expires_at": "2026-12-30T21:00:00.000000Z",
      "access_request_id": "acc_…"
    },
    "agent_name": "ember",
    "scope": "project:demo",
    "current_version": 2,
    "content": {"title": "Storage plan", "body": "Project decision: use local storage"},
    "recipient_chain": [
      {"recipient": "agent:agt_…", "recipient_name": "ember", "covered_by": "this_approval"},
      {"recipient": "provider:local-model", "recipient_name": "local-model", "covered_by": "not_approved"}
    ],
    "digest": "64 hexadecimal digits"
  }
}
```

- `recipient_chain` lists every party that will receive the content. `covered_by`: `this_approval`, `existing_grant`, `not_approved` (needs a separate approval; nothing can be read until then).
- If `preview` is `null`, it cannot be approved, for example because the memory requested does not exist or was deleted. Then offer only to deny it.
- If `current_version` is greater than `proposal.version`, the request is for an old version, and this should be pointed out.

`POST /grant-requests/{id}/approve`: send the `proposal` and `digest` of the preview back unchanged. Returns `{"grant_id": "grt_…", "state": "active"}`. The validity period counts from the moment the preview was made. 409 `conflict` means that the memory, the agent or the chain of recipients changed after the preview: get a new preview and let the user look again.

```json
{"proposal": {"…": "unchanged"}, "digest": "unchanged"}
```

`POST /grant-requests/{id}/deny`, with the request `{}`, returns `{"access_request_id": "acc_…", "state": "denied"}`.

A request that was already decided returns 404 `not_found`.

## Agents and proposals

Added in Phase 3. The text of this section is the contract for the page, together with `tests/web_contract.py`, which checks the
gateway and the fixture against the same schemas.

### Every agent needs both approvals

Reading and disclosing are approved separately, and every agent needs both, for the same version, fields and purpose, and for the
recipient that you have declared behind it. `GET /agents` therefore has these additional fields:

| Field | Meaning |
| --- | --- |
| `recipient_declared` | `false`: nothing can be approved for this agent (409 `recipient_not_declared`), and it receives nothing. Declare one with `hearth-owner agent-provider` |
| `purpose` | What its calls are for if they name nothing. Use it to prefill an approval. May be `null` |
| `propose_scopes` | Where it may propose. Empty by default |
| `may_request_access` | Whether it may ask for access. `false` by default |
| `former_write_scopes` | History from before Phase 3, without any effect |

- `POST /agents/{id}/proposing` with `{"scope": "project:demo", "allowed": true}`, and `POST /agents/{id}/requesting` with
  `{"allowed": true}`, give and withdraw these two permissions and return the agent. Whatever already waits stays waiting.
- `POST /agents/{id}/disable` with `{}` ends the agent for good. Its grants stop and its credential is refused.

A grant (`GET /grants`) additionally has:

- `gives_access`: whether the agent gets this version now through this grant. Show this, not `effective_state`, as the answer.
- `still_needed`: what is missing: `declare_recipient`, `approve_again`, `read`, `disclose`. Empty if nothing can be done with this grant any more.
- `ended_by`: `null`, or why an active grant counts no more although nobody withdrew it: `recipient_changed` (you declared another recipient
  after approving, and declaring the first one again does not bring it back) or `upgrade` (approved before Phase 3). It can still be revoked.

A preview additionally has `still_needed`: what is missing after this approval. After the first of two approvals the page should say so and
offer the second. A preview counts only while everything it shows, and the declared recipient, stay the same. Otherwise the approval is
refused with 409 `conflict` and nothing changes: load the preview again and let the owner look again.

An access request additionally has `cannot_approve`: `null`, `recipient_not_declared`, `recipient_changed` or `upgrade`. If it is not `null`,
`preview` is `null` and an approval is refused. The agent has to ask again, so offer only to deny it.

Wherever the owner stops sharing, say what that does: it ends new access. What an agent has already received stays with it.

### Proposals

An agent cannot write memories. It proposes, and a proposal is not a memory: it is not searched, shared or exported until the owner decides.

`GET /proposals?state=&agent_id=&limit=&cursor=`, newest first, without the text:

```json
{
  "proposal_id": "prp_…", "agent_id": "agt_…", "agent_name": "agent-a", "scope": "project:demo",
  "target_memory_id": null, "base_version": null, "kind": "decision", "title": "Backup time",
  "occurred_at": null, "created_at": "2026-12-30T20:00:00.000000Z", "state": "pending",
  "decided_at": null, "result_memory_id": null, "result_version": null, "conflicts": ["same_title"]
}
```

- `state`: `pending`, `approved` (as proposed), `corrected` (with the owner's changes) or `rejected`.
- `target_memory_id` and `base_version` name the memory that the agent wants changed and the version it had read. Both are `null` for a new memory.

`GET /proposals/{id}` has the text as well (`body`, `evidence`) and what the owner should see first:

- `conflicts`: objects with `type`, `title` and, as far as they apply, `memory_id`, `version`, `status`, `proposal_id`, `agent_id`, `agent_name`.
  `newer_version`: the memory has changed since the agent read it. `same_title`: another memory in this scope has this title.
  `other_proposal`: another proposal waits for the same memory or title. Show them. Nothing is resolved automatically.
- `current`: the present version of `target_memory_id`, for comparing, or `null`.
- `older_grants`: grants for the memories concerned that nobody has withdrawn and that have not expired. An approval makes a new version and
  leaves these on the version they were given for. `gives_access` in each is the same as in `GET /grants`: `false` means that it shares nothing
  now, for example because the upgrade ended it or the other approval is missing.
- `digest`: binds the decision to exactly this.

`POST /proposals/{id}/approve`:

```json
{
  "digest": "as received", "revoke_older_grants": false,
  "correction": {"body": "The owner's own words", "evidence": null}, "replaces_memory_id": "mem_…"
}
```

- `correction` is optional and names only what changes: `kind`, `title`, `body`, `evidence`, `occurred_at`. `null` empties one of the last two.
  The result is then the owner's own statement. The proposal keeps the agent's text.
- `replaces_memory_id` is optional: save the text as the next version of a memory shown under `same_title`. Not for a proposal that already has a target.
- `revoke_older_grants: true` stops the grants under `older_grants` that are for the memory the text becomes a version of. If there are
  older grants but none for that memory, the request is refused with `invalid_request`, because it would stop nothing.
- Answer: `{"proposal_id", "state", "memory_id", "version", "revoked_grants": ["grt_…"]}`. The memory is confirmed by the owner and shared with nobody.
- 409 `conflict`: something shown has changed. 409 `already_decided`: it was decided meanwhile. After 504 load the proposal: its state tells
  whether the approval arrived. It takes effect at most once.

`POST /proposals/{id}/reject` with `{}` returns `{"proposal_id", "state": "rejected"}`. `DELETE /proposals/{id}` (204) removes the text of a
proposal for good; a memory made from it stays.

A memory has `origin`: `null`, or `{"proposal_id", "agent_id", "agent_name", "corrected"}`. Audit rows have `proposal_id`, and `GET /audit`
accepts it as a filter.

### Answers of Ember from before Phase 3

A stored answer that used memories has the `reason` `made_before_upgrade` if it was made before the upgrade. It is never shown again,
whatever is approved. Suggested text: “This answer was made before the upgrade and cannot be checked any more. Approve the memories again and
ask again.” It must not read as if something had been withdrawn, or as if the answer might come back.

## Audit

`GET /audit?actor=&result=&action=&memory_id=&grant_id=&limit=&cursor=`, newest first. Records cannot be changed or deleted, and contain no text, titles, queries or credentials. Looking at the audit log also creates a record.

```json
{
  "items": [{
    "seq": 42,
    "occurred_at": "2026-12-30T20:00:00.000000Z",
    "request_id": "req_0123456789abcdef0123456789abcdef",
    "actor_kind": "agent",
    "actor_id": "agt_0123456789abcdef0123456789abcdef",
    "actor_name": "ember",
    "action": "memory.read.deliver",
    "memory_id": "mem_0123456789abcdef0123456789abcdef",
    "version": 1,
    "grant_id": "grt_0123456789abcdef0123456789abcdef",
    "purpose": "ember chat",
    "recipient": "agent:agt_0123456789abcdef0123456789abcdef",
    "recipient_name": "ember",
    "result": "released",
    "reason": "grant_valid",
    "claimed_actor_id": null
  }],
  "next_cursor": null
}
```

- The `actor` filter corresponds to `actor_kind`: `owner`, `agent`, `unknown` (identity not proven).
- `result`: `allowed` (the operation was completed), `released` (the content was released to the transport layer, which does not mean that the other side received it), `denied`.
- `reason` is a fixed reason code, for example `grant_valid`, `no_read_grant`, `grant_revoked`, `grant_expired`, `version_not_granted`, `provider_not_approved`. Unknown reason codes are shown as they are.
- If `claimed_actor_id` is not empty, someone presented the credential of that agent but did not prove to be it. The credential may have leaked.

## Ember

Ember is an ordinary agent and can read only what the owner approved for it. The gateway gives it only the text the user typed and the conversation identifier, and does not pass on memories the owner has read, credentials or sessions. The Ember service stores the conversations.

When Ember is unavailable, the interfaces of this section return 503 `ember_unavailable`, and the rest of the page works as usual.

`GET /ember/conversations`, most recently updated first:

```json
{
  "items": [{
    "conversation_id": "conv_0123456789abcdef0123456789abcdef",
    "title": "Chat with Ember",
    "created_at": "2026-12-30T20:00:00.000000Z",
    "updated_at": "2026-12-30T20:05:00.000000Z",
    "busy": false
  }],
  "next_cursor": null
}
```

`POST /ember/conversations`, with the request `{}`, returns 201 and the same object.

`GET /ember/conversations/{id}`: the fields above, plus `messages`, oldest first:

```json
{
  "conversation_id": "conv_0123456789abcdef0123456789abcdef",
  "title": "Chat with Ember",
  "created_at": "2026-12-30T20:00:00.000000Z",
  "updated_at": "2026-12-30T20:05:00.000000Z",
  "busy": false,
  "messages": [
    {
      "message_id": "msg_0123456789abcdef0123456789abcdef", "role": "user",
      "created_at": "2026-12-30T20:04:00.000000Z", "withheld": false, "text": "Is the storage plan settled?"
    },
    {
      "message_id": "msg_1123456789abcdef0123456789abcdef", "role": "assistant",
      "created_at": "2026-12-30T20:05:00.000000Z", "withheld": false,
      "text": "The answer generated by the model", "stop_reason": "complete",
      "sources": [{
        "memory_id": "mem_0123456789abcdef0123456789abcdef", "title": "Storage plan",
        "version": 1, "status": "agent_claim", "scope": "project:demo"
      }]
    },
    {
      "message_id": "msg_2123456789abcdef0123456789abcdef", "role": "assistant",
      "created_at": "2026-12-30T20:06:00.000000Z", "withheld": true, "reason": "sources_withdrawn"
    }
  ],
  "before": null
}
```

- Only the latest 20 turns or so are given. If `before` is not `null`, use `?before=<that value>` to get the earlier part, and put it in front of the messages already there.
- `title` is the user's first sentence in the conversation, or an empty string before anything was said.
- If `withheld` is `true`, there is no `text`, no `sources` and no title. `reason` is `sources_withdrawn` (a source was withdrawn, expired or deleted, or Ember can already read a new version of it; the stored answer was erased, and granting permission again does not restore it), `core_unavailable` (it cannot be checked at the moment; it may reappear when read again after the core recovers) or `made_before_upgrade` ([see above](#answers-of-ember-from-before-phase-3)). The interface does not keep text it showed earlier.
- `sources` are the memories Ember actually read, recorded by the service. They are not references claimed by the model. If there are none, it is `[]`. `title` and `status` are `null` if Ember has no permission to read the field. The gateway fills in `scope` through the owner channel; it is `null` if it cannot be found, and is not passed back to Ember.
- If a source is a memory the owner has not confirmed, the service adds a fixed paragraph at the end of `text`, such as `At least one source is unconfirmed.`. It is made from the status at the time of reading and is not written by the model; for the conditions and wording see [EMBER_IPC](EMBER_IPC.md). The page shows it as ordinary text.
- `stop_reason`: `complete`, `length` (the length limit was reached), `cancelled`, `error`.

`DELETE /ember/conversations/{id}` returns 204 and cannot be undone.

`POST /ember/conversations/{id}/cancel`, with the request `{}`, returns `{"cancelled": true}`, or `false` if no turn is in progress.

### Sending a message, and the event stream

`POST /ember/conversations/{id}/messages`, with the request `{"text": "Is the storage plan settled?"}`, 1 to 4000 characters. Read the response body with `fetch`, not with `EventSource`.

A failure before the start is an ordinary JSON error, for example 409 `conversation_busy` or 503 `model_unavailable`. After the start, the status code is 200 and `Content-Type: text/event-stream; charset=utf-8`. Each event is one `event:` line, one `data:` line (a JSON object on a single line) and an empty line. Lines that start with `:` are keep-alive comments and can be ignored.

| Event | `data` | Explanation |
| --- | --- | --- |
| `status` | `{"status": "searching"}` | `queued`, `loading_model`, `searching`, `generating`, `checking` (the answer is written, and it is being checked that its sources are still permitted). Show unknown values as “working” |
| `tool_call` | `{"call_id": "c1", "tool": "memory_search", "state": "finished", "result_count": null, "error": null}` | For the same `call_id`, first `started`, then `finished` or `failed`. `error` is a reason code. `result_count` is always `null`: during generation it is not revealed how many were found, and this must **not** be shown as “nothing found” |
| `sources` | `{"sources": [source object]}` | The complete list, right before `done` and equal to `done.message.sources`. Not sent if there are no sources or the answer is withheld |
| `delta` | `{"text": "…"}` | Append to the current answer. **An answer that depends on memories has none at all**; it arrives as a whole with `done` after the last check. Only an answer that does not depend on any memory is sent piece by piece |
| `done` | `{"message": {assistant message object}}` | Normal end, including cancellation |
| `error` | `{"code": "model_unavailable", "message": "…"}` | Abnormal end. Others are `ember_unavailable`, `core_unavailable`, `timeout`, `internal_error` |

- Exactly one of `done` and `error` appears, and no event follows it. If the connection is closed without either, treat it as `ember_unavailable` and read the conversation again.
- `done.message` is the final result and **replaces** the increments already shown. It may be `withheld`, for example if a grant was withdrawn during generation; then clear the text already shown. On `error`, discard the unfinished text as well, and rely on the conversation as read again.
- Closing the page or aborting `fetch` cancels the turn.
- Inference runs on the local CPU, and the first character can take tens of seconds. Progress must be shown and cancelling allowed.

```text
event: status
data: {"status":"searching"}

event: tool_call
data: {"call_id":"c1","tool":"memory_search","state":"started","result_count":null,"error":null}

event: tool_call
data: {"call_id":"c1","tool":"memory_search","state":"finished","result_count":null,"error":null}

event: status
data: {"status":"generating"}

event: status
data: {"status":"checking"}

event: sources
data: {"sources":[{"memory_id":"mem_…","title":"Storage plan","version":1,"status":"agent_claim","scope":"project:demo"}]}

event: done
data: {"message":{"message_id":"msg_…","role":"assistant","created_at":"…","withheld":false,"text":"……","stop_reason":"complete","sources":[{"memory_id":"mem_…","title":"Storage plan","version":1,"status":"agent_claim","scope":"project:demo"}]}}
```

Ember does not know which memories exist that it cannot read, so it does not request access by itself and only says that it found nothing. The owner shares starting from a memory, see [Sharing on the owner's initiative](#sharing-on-the-owners-initiative). `/grant-requests` is for the requests of other agents. Approval is possible only in the interface for grants and cannot be triggered by the content of a chat.

## Developing before the back end is ready

`tools/web_fixture.py` is a **fake service for development**. It depends only on the standard library, its data is fixed in memory, and a restart restores it:

```sh
python3.11 tools/web_fixture.py --web ./web --port 8788
```

It implements all interfaces, error codes and security headers of this document. Every response carries `X-Hearth-Fixture: 1`, and `dev_fixture` in `/session` and `/status` is `true`; the front end should use this to show a prominent marker for fake data. Its chat text starts with “[FAKE SERVICE]”. It is **not model inference** and must not be used for demonstration or acceptance. The start command of the demo neither contains it nor can start it. It is checked with the same set of schemas as the real gateway, see `tests/web_contract.py`.

| Purpose | How |
| --- | --- |
| Signing in | Fixed sign-in code `F1XT-F1XT-F1XT-F1XT-F1XT`, can be used repeatedly |
| Parts being unavailable | `--core down`, `--ember down`, `--model missing`, `--model loading` |
| Version conflict | Give an old `expected_version` with `PATCH` |
| Change after the preview | After getting a preview, first edit the same memory, then approve; returns 409 |
| Withdrawn answer | The message contains `/withheld` |
| Error in the stream, stream cut off | The message contains `/error`, `/drop` |
| Slow, can be cancelled | The message contains `/slow` |
| No source found | The message contains `/denied` |
| End of the session | `--session-seconds 60` |
