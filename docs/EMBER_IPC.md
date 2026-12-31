# Ember 接口契约 · 版本 1

2026-12-30 · 网关与 Ember 服务之间的接口规范，以及 Ember 与推理服务的启动方式。事件、消息对象和原因码与网页接口契约（`docs/WEB_API.md` 的 Ember 一节）同名同形，网关可原样转发。帧格式与[核心 IPC](IPC.md) 相同。取舍见[决策 020 起](DECISIONS.md)。

## 进程与边界

```text
浏览器 → 网关 → ember.sock → hearth-ember（uid ember）→ agent.sock → 核心
                                  └→ inference.sock → llama-server（uid inference）
```

- 网关只传用户输入的文字和对话标识。**不得**传入所有者读到的记忆、所有者凭据或会话令牌，未列出的参数一律拒绝。
- Ember 只用自己的 Agent 凭据，经 Agent 通道读取。它没有所有者通道的代码路径，也没有写入、批准或申请扩大授权的方法。它不知道有哪些读不到的记忆，所以不会自行提出访问申请，而是告诉用户没有找到，并说明可由所有者共享。
- 推理服务不接触核心，只收到 Ember 发来的提示。
- Ember 返回的文字、标题和错误都按不可信文本处理，不执行其中的 HTML、链接或指令。

## 授权前提

Ember 登记为有模型商的 Agent：本地模型也是 Agent 背后的一方，见[决策 008](DECISIONS.md)。因此内容到达模型前，同一记忆版本须同时有

1. 对 `agent:<ember>` 的 `read` 授权，
2. 对 `provider:<模型名>` 的 `disclose` 授权，

两者目的都为固定字符串 **`ember chat`**（须先由所有者登记，代码常量 `hearth.ember.PURPOSE`）。只有其中一个时，核心对 Ember 表现为没有这条记忆。

可读字段是两个授权字段的交集。建议授予 `title`、`body`、`assertion_status`。没有 `body` 时模型只看到标题，没有 `assertion_status` 时来源的 `status` 为 `null`，并对模型标为状态未知。模型商名称见 `hearth.ember.PROVIDER`。

## 套接字与对端核对

全部是 Unix 流套接字，没有 TCP 监听。

| 套接字 | 监听者 | 分离部署的目录 | 套接字模式 |
| --- | --- | --- | --- |
| `ember.sock` | ember | `ember:<网关与 ember 的组>`，`2750` 或 `2710` | 0660 |
| `inference.sock` | inference | `inference:<ember 与 inference 的组>`，`2750` 或 `2710` | 0660 |

套接字的属组由 setgid 目录继承，监听者不必加入该组。单用户开发时目录为 0700，套接字为 0600。

`ember.sock` 两端都用 `SO_PEERCRED` 核对 uid，不符即关闭，没有凭据。Ember 连接 `inference.sock` 和核心时也核对对端 uid。llama-server 自己不核对来者，只靠目录与套接字的组权限，因此 `inference` 的组只能有 `ember` 一个成员。

## 启动、就绪、健康与停止

下载和构建是单独的明确步骤，运行时没有外部网络需求：

```sh
hearth-ember setup --model-dir <模型目录>
```

固定版本与 SHA-256，不符即失败，可重复执行。`<模型目录>` 须在仓库外，完成后对其他用户只读，推理 uid 须能进入。

先启动推理服务，再启动 Ember。两者都在前台运行，互不依赖启动顺序：推理服务没有就绪时 Ember 仍可读取旧对话。

```sh
# uid inference
hearth-inference serve --model-dir <模型目录> --socket <runtime>/inference/inference.sock --shared

# uid ember
hearth-ember serve \
  --socket <runtime>/ember/ember.sock --shared --gateway-uid <网关 uid> \
  --core-socket <runtime>/agent/agent.sock --core-uid <核心 uid> \
  --credential-file <ember 的 0600 凭据文件> \
  --inference-socket <runtime>/inference/inference.sock --inference-uid <推理 uid> \
  --state-dir <ember 私有的 0700 目录>
```

| 项 | 说明 |
| --- | --- |
| `--shared` | 分离部署使用。目录须为 `2750` 或 `2710`，套接字为 0660。不给时目录须为 0700，套接字为 0600 |
| `--gateway-uid`、`--core-uid`、`--inference-uid` | 省略时为自己的 uid，只适合单用户开发 |
| `--core-socket`、`--core-uid`、`--credential-file` | 可改用环境变量 `HEARTH_AGENT_SOCKET`、`HEARTH_CORE_UID`、`HEARTH_AGENT_CREDENTIAL_FILE`，与 `run-role` 给 Agent 的相同 |
| `--state-dir` | 对话库 `ember.db`，不含记忆正文 |

就绪信号各为 stderr 的一行：`hearth-inference: ready`（模型已载入）与 `hearth-ember: ready`（套接字已监听）。启动失败时退出码非零，并在 stderr 写一行原因。

健康检查：`hearth-ember health --socket <ember.sock> --ember-uid <uid>` 以网关的 uid 运行，输出下文 `health` 的 JSON，`status` 为 `ok` 时退出码 0，否则 1。停止：向进程发送 SIGTERM，进行中的一轮记为中断，两者都正常退出且不留子进程。

## 帧与握手

4 字节无符号大端长度，后接一个 UTF-8 JSON 对象，上限 1 MiB。首帧 `{"protocol": 1}`，成功响应 `{"id": "", "ok": true, "result": {"protocol": 1}}`。

```text
{"id": "...", "method": "...", "params": {...}}
{"id": "...", "ok": true, "result": {...}}
{"id": "...", "ok": false, "error": {"code": "...", "message": "...", "request_id": null}}
```

每个连接同时只有一个请求，`send` 占用连接直到结束，`cancel` 须用另一个连接。最多 16 个连接。网关可直接使用 `hearth.ember.client.EmberClient(path, ember_uid)`：`call(method, params)` 返回结果，`send(conversation_id, text)` 逐个产生 `(event, data)`，失败时抛出 `HearthError`。

## 方法

| 方法 | 参数 | 结果 |
| --- | --- | --- |
| `health` | 无 | 见下 |
| `conversation_list` | `cursor?`，`limit?`（至多 100，默认 50） | `{"items": [对话], "next_cursor": …}`，最近更新的在前 |
| `conversation_create` | 无 | 对话 |
| `conversation_get` | `conversation_id`，`before?` | 对话，另加 `messages`（旧的在前）和 `before` |
| `conversation_delete` | `conversation_id` | `{}`。先取消进行中的一轮 |
| `send` | `conversation_id`，`text`（1 至 4000 字） | 事件流 |
| `recheck` | 无 | `{}`。向核心核对全部未撤回回答的来源，被拒绝的立即擦除。网关在撤销、编辑和删除成功后调用，不说明改了什么 |
| `cancel` | `conversation_id` | `{"cancelled": true 或 false}` |

`conversation_get` 每页最近 20 问答。结果的 `before` 不为 `null` 时，作为参数取更早的一页，放在前面。

`health`：

```json
{"status": "ok", "model": {"state": "ok", "name": "…"}, "core": {"state": "ok"}}
```

`model.state` 为 `ok`、`loading` 或 `unavailable`。没有模型文件时推理服务不会启动，此处为 `unavailable`，由启动器区分 `missing`。`core.state` 为 `ok`、`unavailable` 或 `unauthenticated`，每次都实际询问，最多 3 秒。`status` 在两者都为 `ok` 时是 `ok`，否则为 `degraded`。

对话：`{"conversation_id": "conv_…", "title": "…", "created_at": "…", "updated_at": "…", "busy": false}`。标题取自用户在该对话的第一句话，不由模型生成，未发言时为空串。

## 消息

```text
{"message_id": "msg_…", "role": "user", "created_at": "…", "withheld": false, "text": "…"}
{"message_id": "msg_…", "role": "assistant", "created_at": "…", "withheld": false,
 "text": "…", "stop_reason": "complete", "sources": [来源]}
{"message_id": "msg_…", "role": "assistant", "created_at": "…", "withheld": true, "reason": "…"}
```

`stop_reason` 为 `complete`、`length`、`cancelled` 或 `error`（出错或服务中断，文字可能为空）。

助手消息的 `text` 是模型的原文，必要时由服务在末尾另起段落加上固定说明，段落之间空一行：

| 条件 | 中文提问 | 其他提问 |
| --- | --- | --- |
| 任一来源的 `status` 不是 `user_confirmed`，包括 `null` 和未知值 | `至少一条来源未经确认。` | `At least one source is unconfirmed.` |
| 任一来源的 `status` 是 `disputed`，加在上一条之后 | `至少一条来源有争议。` | `At least one source is disputed.` |

- 按这一次读取时核对到的状态决定，所以所有者确认或标错之后，再读同一回答时说明随之变化。语言取该回答所对应的提问，与分页无关。
- 说明**不存储，也不交给模型**。模型的原文不改动，只有末尾已有完全相同的一段时才不重复。
- 没有来源、文字为空或已取消时不加。`withheld` 的消息没有 `text`，也就没有说明。

| `reason` | 含义 | 存储的文字 |
| --- | --- | --- |
| `sources_withdrawn` | 某个来源已撤权、过期、删除，或 Ember 已可读到它的新版本 | **已擦除**，重新授权也不恢复 |
| `core_unavailable` | 暂时无法向核心核对 | 保留，恢复后可再读 |

来源：`{"memory_id": "mem_…", "title": …, "version": 1, "status": …, "scope": null}`。

- 来源是交给模型的全部记忆，不只是回答用到的。搜索会带出只有部分相关的记忆，所以“没有找到”的回答也可能有来源和上述说明。
- 来源是本轮的工具结果，加上上下文中较早回答所依据的来源，由服务记录，不从模型文字解析。
- `title` 和 `status` 不存储，每次读取时向核心重新获取，未获授权时为 `null`。
- `scope` 恒为 `null`，因为 Agent 通道不返回范围。网关可用 `memory_id` 经所有者通道补上。

## 事件流

每个事件一帧：`{"id": "...", "event": "<名称>", "data": {...}}`。

| 事件 | `data` |
| --- | --- |
| `status` | `{"status": "queued" \| "loading_model" \| "searching" \| "generating" \| "checking"}`。`checking`：回答已写完，正在核对来源仍获准 |
| `tool_call` | `{"call_id": "c1", "tool": "memory_search", "state": "started" \| "finished" \| "failed", "result_count": null, "error": null 或原因码}` |
| `sources` | `{"sources": [来源]}`，完整列表，紧接在 `done` 之前，与 `done.message.sources` 相同。没有来源或回答被扣留时不发 |
| `delta` | `{"text": "…"}`，只用于不依赖任何记忆的文字 |
| `done` | `{"message": 助手消息}` |
| `error` | `{"code": "…", "message": "…"}` |

`done` 与 `error` 恰好出现一个并结束该请求。开始前的拒绝是普通失败响应，不是事件。取消以 `done` 结束，`stop_reason` 为 `cancelled`。网关断开连接等于取消。

`done.message` **替换**已显示的增量。它可能为 `withheld`，此时须清除已显示的文字。网关不缓存、不重放事件。来源没有变化时，随后 `conversation_get` 返回同样的消息。

### 依赖记忆的回答整体放行

一轮只要依赖任何记忆，无论是自己的搜索结果还是上下文中较早回答的来源，就整体扣住：

1. 生成期间只有 `status` 和 `tool_call` 事件，没有 `delta`、`sources`、标题或找到的条数。`result_count` 因此恒为 `null`，字段保留以兼容，条数以 `sources` 为准。
2. 写完后发出 `checking`，经 Agent 通道逐个重新读取全部来源。
3. 全部获准才发出 `sources` 和含全文的 `done`。任何一个被拒绝时，`done` 只含 `sources_withdrawn` 标记。核心无法判断时只含 `core_unavailable` 标记，已写完的文字留在 Ember 的私有库中，之后读取对话时重新核对，通过才显示。
4. 生成期间仍定期核对，被拒绝或核心不可用时提前结束，结果同上。

取消依赖记忆的一轮时，未放行的文字直接丢弃，`text` 为空串，`stop_reason` 为 `cancelled`，其来源标题同样先核对。`error` 事件只含固定的代码和消息。

不依赖记忆的一轮照常逐段发出 `delta`。模型可能先写几个字再搜索，这些字写成时提示中没有任何记忆：来源在内容进入提示之前登记，所以每次生成开始时依赖集合已经完整。搜索有结果后，后续文字全部扣住。

页面因此看不到依赖记忆的回答逐字出现，应显示状态和已用时间，并允许取消。实测等待时间见[决策 024](DECISIONS.md)。

不同对话的请求排队使用同一个模型，等待时状态为 `queued`，最多 4 个。

## 核心挂起时

每一步的全部核心调用合计最多 25 秒，核心没有运行时约 3 至 6 秒即放弃，见[决策 026](DECISIONS.md)。

- `send` 在存入消息之前检查核心，不应答时直接以 `core_unavailable` 拒绝。
- 搜索时放弃，以 `error` 结束。已经依赖记忆的一轮以 `core_unavailable` 扣留标记结束。模型随即空出，对话不再是 `busy`。
- 沉默不是拒绝，**不擦除任何已存的回答**，恢复后重新核对。
- 模型写作的时间不计入，只受每轮 300 秒限制。
- 网关须等得更久：一般调用 30 秒，`health` 10 秒，`send` 的第一帧 20 秒。`recheck` 没有人等待，逐批核对，核心不应答时停止。

## 错误码

除核心已有的 `invalid_request`、`not_found`、`limit_exceeded`、`unavailable` 和 `internal_error` 外：

| 代码 | 含义 |
| --- | --- |
| `conversation_busy` | 该对话有一轮正在进行 |
| `core_unavailable` | 无法向核心核对，已拒绝。不会在没有核心时继续回答。已依赖记忆的一轮改以 `done` 的扣留标记结束 |
| `model_unavailable` | 推理服务不可用 |
| `timeout` | 超过一轮的时间上限 |

`EmberClient` 连不上 Ember 时抛出 `unavailable`，网关对应为 `ember_unavailable`。错误消息按代码固定，不含用户文字、记忆内容或模型输出。
