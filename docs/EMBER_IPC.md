# Ember interface contract · version 1

2026-12-30 · Specification of the interface between the gateway and the Ember service, and of how Ember and the inference service are started. Events, message objects and reason codes have the same names and shapes as in the web interface contract (the Ember section of `docs/WEB_API.md`), so the gateway can pass them on unchanged. The frame format is that of the [core IPC](IPC.md). For the trade-offs see [decision 020 and later](DECISIONS.md).

## Processes and boundaries

```text
browser → gateway → ember.sock → hearth-ember (uid ember) → agent.sock → core
                                      └→ inference.sock → llama-server (uid inference)
```

- The gateway passes only the text the user typed and the conversation identifier. It **must not** pass in memories the owner has read, the owner credential or session tokens. Arguments that are not listed are always refused.
- Ember uses only its own agent credential and reads through the agent channel. It has no code path for the owner channel, and no methods to write, approve or ask for wider permissions. It does not know which memories exist that it cannot read, so it does not request access by itself. Instead it tells the user that it found nothing and explains that the owner can share.
- The inference service does not touch the core. It receives only the prompts that Ember sends.
- Text, titles and errors returned by Ember are all treated as untrusted text. HTML, links and instructions in them are not executed.

## Conditions for access

Ember is registered as an agent with a model provider: the local model is a party behind the agent too, see [decision 008](DECISIONS.md). Before content reaches the model, the same version of a memory therefore needs both

1. a `read` grant for `agent:<ember>`, and
2. a `disclose` grant for `provider:<model name>`.

The purpose of both is the fixed string **`ember chat`** (which the owner has to register first; the constant in the code is `hearth.ember.PURPOSE`). With only one of them, the core behaves towards Ember as if the memory did not exist.

The readable fields are the intersection of the fields of both grants. Granting `title`, `body` and `assertion_status` is recommended. Without `body` the model sees only the title. Without `assertion_status` the `status` of the source is `null`, and the model is told that the status is unknown. For the name of the model provider see `hearth.ember.PROVIDER`.

## Sockets and checking the peer

All are Unix stream sockets; nothing listens on TCP.

| Socket | Listener | Directory in a separated deployment | Socket mode |
| --- | --- | --- | --- |
| `ember.sock` | ember | `ember:<group of the gateway and ember>`, `2750` or `2710` | 0660 |
| `inference.sock` | inference | `inference:<group of ember and inference>`, `2750` or `2710` | 0660 |

The group of a socket is inherited from the setgid directory, so the listener does not have to be a member of it. In single-user development the directories are 0700 and the sockets 0600.

On `ember.sock` both ends check the uid with `SO_PEERCRED` and close the connection if it does not match; there is no credential. Ember also checks the peer uid when connecting to `inference.sock` and to the core. llama-server itself does not check who connects and relies only on the group permissions of the directory and the socket, so `ember` must be the only member of the group of `inference`.

## Start, readiness, health and stop

Downloading and building is a separate, explicit step. Nothing needs an external network at run time:

```sh
hearth-ember setup --model-dir <model directory>
```

The versions and SHA-256 values are pinned; a mismatch is a failure, and the command can be repeated. `<model directory>` must be outside the repository. Once complete it is read-only for other users, and the inference uid must be able to enter it.

Start the inference service first, then Ember. Both run in the foreground, and neither depends on the order: while the inference service is not ready, Ember can still read earlier conversations.

```sh
# uid inference
hearth-inference serve --model-dir <model directory> --socket <runtime>/inference/inference.sock --shared

# uid ember
hearth-ember serve \
  --socket <runtime>/ember/ember.sock --shared --gateway-uid <gateway uid> \
  --core-socket <runtime>/agent/agent.sock --core-uid <core uid> \
  --credential-file <0600 credential file of ember> \
  --inference-socket <runtime>/inference/inference.sock --inference-uid <inference uid> \
  --state-dir <0700 directory private to ember>
```

| Item | Explanation |
| --- | --- |
| `--shared` | For separated deployments. The directory must be `2750` or `2710`, and the socket is 0660. Without it the directory must be 0700, and the socket is 0600 |
| `--gateway-uid`, `--core-uid`, `--inference-uid` | If omitted, its own uid; suitable only for single-user development |
| `--core-socket`, `--core-uid`, `--credential-file` | The environment variables `HEARTH_AGENT_SOCKET`, `HEARTH_CORE_UID` and `HEARTH_AGENT_CREDENTIAL_FILE` can be used instead; they are the same as `run-role` gives to agents |
| `--state-dir` | The conversation database `ember.db`, without the text of memories |

Each signals readiness with one line on stderr: `hearth-inference: ready` (the model is loaded) and `hearth-ember: ready` (the socket is listening). If the start fails, the exit code is not zero and one line with the reason is written to stderr.

Health check: `hearth-ember health --socket <ember.sock> --ember-uid <uid>`, run under the gateway's uid, prints the JSON of `health` below. The exit code is 0 if `status` is `ok`, otherwise 1. Stop: send SIGTERM to the process. A turn in progress is recorded as interrupted, and both exit normally without leaving child processes.

## Frames and handshake

A 4-byte unsigned big-endian length, followed by one UTF-8 JSON object, at most 1 MiB. The first frame is `{"protocol": 1}`, and the response on success is `{"id": "", "ok": true, "result": {"protocol": 1}}`.

```text
{"id": "...", "method": "...", "params": {...}}
{"id": "...", "ok": true, "result": {...}}
{"id": "...", "ok": false, "error": {"code": "...", "message": "...", "request_id": null}}
```

A connection has only one request at a time. `send` occupies the connection until it ends, so `cancel` needs another one. There are at most 16 connections. The gateway can use `hearth.ember.client.EmberClient(path, ember_uid)` directly: `call(method, params)` returns the result, `send(conversation_id, text)` yields `(event, data)` one by one, and `HearthError` is raised on failure.

## Methods

| Method | Arguments | Result |
| --- | --- | --- |
| `health` | None | See below |
| `conversation_list` | `cursor?`, `limit?` (at most 100, 50 by default) | `{"items": [conversation], "next_cursor": …}`, most recently updated first |
| `conversation_create` | None | Conversation |
| `conversation_get` | `conversation_id`, `before?` | Conversation, plus `messages` (oldest first) and `before` |
| `conversation_delete` | `conversation_id` | `{}`. Cancels a turn in progress first |
| `send` | `conversation_id`, `text` (1 to 4000 characters) | Event stream |
| `recheck` | None | `{}`. Checks the sources of all answers not yet withdrawn with the core, and immediately erases those that are refused. The gateway calls it after a successful withdrawal, edit or deletion, without saying what changed |
| `cancel` | `conversation_id` | `{"cancelled": true or false}` |

`conversation_get` gives the latest 20 questions and answers per page. If `before` in the result is not `null`, pass it as an argument to get the earlier page, and put that in front.

`health`:

```json
{"status": "ok", "model": {"state": "ok", "name": "…"}, "core": {"state": "ok"}}
```

`model.state` is `ok`, `loading` or `unavailable`. Without a model file the inference service does not start, and the value here is `unavailable`; the launcher is what distinguishes `missing`. `core.state` is `ok`, `unavailable` or `unauthenticated`; it really asks every time, for at most 3 seconds. `status` is `ok` if both are `ok`, otherwise `degraded`.

Conversation: `{"conversation_id": "conv_…", "title": "…", "created_at": "…", "updated_at": "…", "busy": false}`. The title is the user's first sentence in the conversation, not generated by the model, and an empty string before anything was said.

## Messages

```text
{"message_id": "msg_…", "role": "user", "created_at": "…", "withheld": false, "text": "…"}
{"message_id": "msg_…", "role": "assistant", "created_at": "…", "withheld": false,
 "text": "…", "stop_reason": "complete", "sources": [source]}
{"message_id": "msg_…", "role": "assistant", "created_at": "…", "withheld": true, "reason": "…"}
```

`stop_reason` is `complete`, `length`, `cancelled` or `error` (an error or an interruption of the service; the text may be empty).

The `text` of an assistant message is the model's original text. Where necessary, the service adds fixed statements at the end as paragraphs of their own, separated by an empty line. The Chinese texts are written here as `\u` escapes; they say the same as the English ones:

| Condition | Question in Chinese | Other questions |
| --- | --- | --- |
| The `status` of any source is not `user_confirmed`, including `null` and unknown values | `\u81f3\u5c11\u4e00\u6761\u6765\u6e90\u672a\u7ecf\u786e\u8ba4\u3002` | `At least one source is unconfirmed.` |
| The `status` of any source is `disputed`; added after the previous one | `\u81f3\u5c11\u4e00\u6761\u6765\u6e90\u6709\u4e89\u8bae\u3002` | `At least one source is disputed.` |

- It depends on the statuses checked for this particular read. After the owner confirms something or marks it as wrong, the statement therefore changes when the same answer is read again. The language is that of the question the answer belongs to, regardless of paging.
- The statement is **neither stored nor given to the model**. The model's original text is not changed. Only if exactly the same paragraph is already at the end is it not repeated.
- Nothing is added if there are no sources, the text is empty or the turn was cancelled. A `withheld` message has no `text`, and so no statement either.

| `reason` | Meaning | Stored text |
| --- | --- | --- |
| `sources_withdrawn` | A source was withdrawn, expired or deleted, or Ember can already read a new version of it | **Erased**; granting permission again does not restore it |
| `core_unavailable` | It cannot be checked with the core at the moment | Kept; can be read again after recovery |

Source: `{"memory_id": "mem_…", "title": …, "version": 1, "status": …, "scope": null}`.

- The sources are all memories given to the model, not only those used in the answer. A search can bring up memories that are only partly relevant, so an answer that says “nothing found” may also have sources and the statements above.
- The sources are the tool results of this turn plus the sources of the earlier answers in the context. The service records them; they are not parsed from the model's text.
- `title` and `status` are not stored. They are fetched from the core again at every read, and are `null` if not authorized.
- `scope` is always `null`, because the agent channel does not return the scope. The gateway can fill it in through the owner channel, using `memory_id`.

## Event stream

One frame per event: `{"id": "...", "event": "<name>", "data": {...}}`.

| Event | `data` |
| --- | --- |
| `status` | `{"status": "queued" \| "loading_model" \| "searching" \| "generating" \| "checking"}`. `checking`: the answer is written, and it is being checked that its sources are still permitted |
| `tool_call` | `{"call_id": "c1", "tool": "memory_search", "state": "started" \| "finished" \| "failed", "result_count": null, "error": null or reason code}` |
| `sources` | `{"sources": [source]}`, the complete list, right before `done` and equal to `done.message.sources`. Not sent if there are no sources or the answer is withheld |
| `delta` | `{"text": "…"}`, only for text that does not depend on any memory |
| `done` | `{"message": assistant message}` |
| `error` | `{"code": "…", "message": "…"}` |

Exactly one of `done` and `error` appears and ends the request. A refusal before the start is an ordinary failure response, not an event. A cancellation ends with `done`, with `stop_reason` `cancelled`. If the gateway closes the connection, that is the same as cancelling.

`done.message` **replaces** the increments already shown. It may be `withheld`, and then the text already shown must be cleared. The gateway does not cache or replay events. If the sources have not changed, `conversation_get` afterwards returns the same message.

### Answers that depend on memories are released as a whole

As soon as a turn depends on any memory, whether through its own search results or through the sources of an earlier answer in the context, it is held back as a whole:

1. During generation there are only `status` and `tool_call` events, without `delta`, `sources`, titles or the number of results. `result_count` is therefore always `null`; the field is kept for compatibility, and `sources` is authoritative for the number.
2. When the answer is written, `checking` is sent, and all sources are read again one by one through the agent channel.
3. Only if all are permitted are `sources` and `done` with the full text sent. If any is refused, `done` contains only the marker `sources_withdrawn`. If the core cannot decide, it contains only the marker `core_unavailable`; the finished text stays in Ember's private database, is checked again when the conversation is read later, and is shown only if it passes.
4. There are still regular checks during generation. If something is refused or the core is unavailable, the turn ends early with the same results as above.

When a turn that depends on memories is cancelled, text not yet released is simply discarded: `text` is an empty string and `stop_reason` is `cancelled`. The titles of its sources are checked first in the same way. An `error` event contains only a fixed code and message.

A turn that does not depend on memories sends `delta` piece by piece as usual. The model may write a few words before it searches. When these were written there was no memory in the prompt: sources are registered before content enters the prompt, so the set of dependencies is already complete whenever generation starts. Once a search has results, all text after it is held back.

The page therefore does not see an answer that depends on memories appear word by word. It should show the state and the time elapsed, and allow cancelling. For measured waiting times see [decision 024](DECISIONS.md).

Requests of different conversations queue for the same model, with the state `queued` while they wait, at most 4 of them.

## When the core hangs

All core calls of one step may take at most 25 seconds together. If the core is not running, Ember gives up after about 3 to 6 seconds, see [decision 026](DECISIONS.md).

- `send` checks the core before storing the message, and refuses directly with `core_unavailable` if it does not answer.
- If it gives up during a search, the turn ends with `error`. A turn that already depends on memories ends with the `core_unavailable` marker that the answer is withheld. The model is free right away, and the conversation is no longer `busy`.
- Silence is not a refusal. **No stored answer is erased**; they are checked again after recovery.
- The time the model spends writing does not count; only the limit of 300 seconds per turn applies to it.
- The gateway has to wait longer: 30 seconds for ordinary calls, 10 seconds for `health`, and 20 seconds for the first frame of `send`. Nobody waits for `recheck`; it checks in batches and stops if the core does not answer.

## Error codes

In addition to `invalid_request`, `not_found`, `limit_exceeded`, `unavailable` and `internal_error`, which the core already has:

| Code | Meaning |
| --- | --- |
| `conversation_busy` | A turn is in progress in this conversation |
| `core_unavailable` | It cannot be checked with the core, so it was refused. Ember does not go on answering without the core. A turn that already depends on memories ends with the withheld marker in `done` instead |
| `model_unavailable` | The inference service is unavailable |
| `timeout` | The time limit of a turn was exceeded |

`EmberClient` raises `unavailable` when it cannot reach Ember, which the gateway maps to `ember_unavailable`. Error messages are fixed for each code and contain no user text, memory content or model output.
