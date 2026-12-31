# 本机网页接口契约 · 版本 1

2026-12-30 · 接口规范，供前端与网关共同遵守。标为“已定”的部分只做兼容性新增，其他改动须先与使用方商定。实现与验证状态见[路线](ROADMAP.md)和[安全边界](SECURITY.md)。网关与 Ember 服务之间的协议见 `docs/EMBER_IPC.md`。

## 与先前约定的差异

核心的真实模型与先前口头约定有以下不同，以本文为准。

| 先前约定 | 实际 | 前端要做的 |
| --- | --- | --- |
| 状态恰为 `claim`、`user_confirmed`、`unverified_import` | 核心有五种：`agent_claim`、`inference`、`user_confirmed`、`disputed`、`unverified_import` | 约定中的 `claim` 即 `agent_claim`。`disputed` 不能显示成普通说法。历史版本另看 `superseded_by` |
| 批准只需 `POST .../approve` | 核心把批准绑定到所有者看到的内容 | 先取 `GET /grant-requests/{id}`，展示后把其中的 `proposal` 和 `digest` 原样送回 |
| `/grant-requests` 列出全部申请 | 核心只列出未处理的 | 处理过的申请看 `/grants` 和 `/audit` |
| 授权状态只有启用与撤销 | `active`、`revoked`、`imported_inactive`。过期的授权仍是 `active` | 用网关附加的 `effective_state` 显示 |
| 确认针对一条记忆 | 核心确认的是某一个版本 | 确认时带上用户正在看的 `version` |
| 新建、删除视核心而定 | 所有者通道都支持 | `POST /memories` 与 `DELETE /memories/{id}` 可用，删除不可撤销 |

## 服务与地址

- 一个进程同时提供静态文件和接口，地址 `http://127.0.0.1:8790`，端口可配置。只绑定回环地址，拒绝其他地址。
- 接口在 `/api/v1` 下，下文省略此前缀。其他路径是 `web/` 目录中的静态文件，`/` 对应 `web/index.html`。
- 只接受 `Host` 为 `127.0.0.1:<端口>` 或 `localhost:<端口>`。两者的会话互不相通，建议固定使用 `127.0.0.1`。
- 从另一台电脑查看时，用相同端口转发：`ssh -N -L 127.0.0.1:8790:127.0.0.1:8790 <主机>`，然后在本机打开 `http://127.0.0.1:8790`。端口不同时 `Host` 不符，会被拒绝。

## 前端文件

- 全部在仓库根目录的 `web/`，为直接可用的 `index.html`、CSS、JS 模块和图片。没有构建步骤，不访问外部网络。
- 只提供这些扩展名：`.html .css .js .mjs .json .svg .png .jpg .webp .ico .woff2 .webmanifest`。点开头的文件、链接和目录列表都返回 404。
- 没有 SPA 回退，未知路径返回 404，页面内路由用 `#`。
- 所有响应都带以下 CSP，前端不能放宽：

```text
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self';
font-src 'self'; connect-src 'self'; manifest-src 'self'; form-action 'self';
base-uri 'none'; frame-ancestors 'none';
require-trusted-types-for 'script'; trusted-types 'none'
```

因此不能用内联脚本、`onclick=` 属性、`style=` 属性、`<style>`、`data:` 图片和 `eval`，也不能把字符串赋给 `innerHTML`。用 `textContent`、`createElement` 和 `element.style.x = …`。记忆正文、标题和模型输出一律是不可信文本，不按 HTML 或 Markdown 执行。

- 登录码和记忆内容都不写入 `localStorage`、`sessionStorage`、`IndexedDB`、URL 或控制台。`csrf_token` 只放在 `sessionStorage` 和内存中，理由见“会话”。

## 会话

启动命令在终端显示一次性登录码，形如 `7K3M-Q2XW-9FHT-4B6N-RC8D`。它 10 分钟内有效，用过即废，签发新码时旧码作废。用户把它输入页面，前端用 POST 提交。大小写、空格和连字符不影响。登录码不出现在 URL 中，前端也不从 URL 读取。

登录后得到两个秘密，**缺一不可**：

- Cookie，`HttpOnly; SameSite=Strict; Path=/`，脚本读不到，浏览器自动附带。
- `csrf_token`，只在 `POST /session` 的响应中给出。前端存入 `sessionStorage`，并在 `/api/v1` 的**每个请求**上带 `X-Hearth-CSRF: <csrf_token>`，读取和流式发送也一样。只有 `POST /session` 不需要。

需要两个，是因为浏览器的 Cookie 不区分端口：用户打开本机其他端口的网页时，那个服务也会收到 Hearth 的 Cookie。`sessionStorage` 按端口隔离，它拿不到令牌，单凭 Cookie 读不到任何数据，也换不到令牌。

前端规则只有一条：**任何 401 `unauthenticated` 都清除已存的令牌并显示登录码页面**，不重试。退出后同样清除。

刷新页面不受影响。新标签页没有令牌，须输入新的登录码，启动器有单独的命令签发，不必重启，签发也不影响已有会话。新标签页登录后加入同一会话，原标签页继续可用，任一标签页退出则全部退出。同一会话最多 16 个标签页。

会话闲置 2 小时或登录满 12 小时后失效。会话只存在网关内存中，**网关重启后全部失效**，须用新登录码重新登录。

`GET /session` 不需要登录，页面加载时先调用，已存有令牌时带上请求头。没有会话，或两个秘密缺了一个，都得到：

```json
{"authenticated": false, "csrf_token": null, "expires_at": null, "dev_fixture": false}
```

`POST /session`，请求 `{"code": "7K3M-Q2XW-9FHT-4B6N-RC8D"}`，成功返回 200：

```json
{
  "authenticated": true,
  "csrf_token": "p3Jx…43 个字符",
  "expires_at": "2026-12-31T08:00:00.000000Z",
  "dev_fixture": false
}
```

两个秘密都有效时，`GET /session` 返回同样的内容，`csrf_token` 就是请求带来的那个。

登录码错误、过期或用过都返回 401 `login_code_rejected`，不区分原因。`DELETE /session` 退出，返回 204。

`expires_at` 是满 12 小时的时刻，闲置可能使会话更早结束。

## 通用规则

- 请求体为 JSON 对象，`Content-Type: application/json`，不超过 512 KiB。没有内容的 `POST` 也发送 `{}`。多余的字段和查询参数都会被拒绝。
- 响应为 JSON，字段名用 snake_case。时间为 UTC 的 ISO 8601，例如 `2026-12-30T20:00:00.000000Z`。`occurred_at` 例外，它保留作者写入时的时区。
- 除 `GET /session` 与 `POST /session` 外，所有接口都需要会话。读取也需要，因为本机其他用户能连接回环端口。
- 没有 CORS。跨站请求一律拒绝。所有响应带 `Cache-Control: no-store`。
- 未知的附加字段和未来新增的枚举值应容忍，按普通文字显示。

### 分页

列表返回 `{"items": [...], "next_cursor": null}`。有下一页时 `next_cursor` 是不透明字符串，原样放进 `?cursor=`，并保持相同的筛选条件。`limit` 默认 50，上限 100，`/audit` 的上限为 200。各页是独立读取，期间的改动可能造成遗漏或重复。

带筛选时，一页可能少于 `limit` 甚至为空而 `next_cursor` 不为空，此时继续取下一页。

### 错误

```json
{"error": {"code": "version_conflict", "message": "The expected version is not current. Nothing was changed."}}
```

界面只按 `code` 判断。`message` 是固定的英文说明，不含任何数据，不直接展示给用户。

| HTTP | `code` | 含义与处理 |
| --- | --- | --- |
| 400 | `invalid_request` | 参数或请求体不合规则，修改后再试 |
| 400 | `host_rejected` | `Host` 不在允许清单，多半是转发端口不同 |
| 401 | `unauthenticated` | 没有会话、已失效，或 Cookie 与令牌缺一。清除令牌，显示登录码页面 |
| 401 | `login_code_rejected` | 登录码无效，只出现在 `POST /session` |
| 403 | `origin_rejected` | 不是同源请求 |
| 403 | `forbidden` | 核心不允许此操作 |
| 404 | `not_found` | 不存在或已删除、已处理 |
| 405 | `method_not_allowed` | 路径不支持该方法 |
| 409 | `version_conflict` | `expected_version` 已不是当前版本，什么都没改。取新版本给用户比较 |
| 409 | `conflict` | 与现状冲突，什么都没改。批准时表示内容在预览后变了，须重新取预览并重新确认 |
| 409 | `conversation_busy` | 该对话有一轮正在进行 |
| 409 | `already_decided` | The proposal has been decided meanwhile. Load it again |
| 409 | `recipient_not_declared` | The agent has no declared recipient, so nothing can be approved for it |
| 409 | `request_outdated` | The agent has to ask again, see `cannot_approve`. Only deny it |
| 413 | `body_too_large` | 请求体过大 |
| 415 | `unsupported_media_type` | `Content-Type` 不是 JSON |
| 429 | `limit_exceeded` | 达到上限，什么都没改 |
| 500 | `internal_error` | 网关或核心出错 |
| 503 | `core_unavailable` | 核心没有运行、没有应答或自己拒绝了。记忆与授权功能都停用。对写请求而言，**确实没有执行** |
| 503 | `ember_unavailable` | Ember 服务不可用。其余功能照常 |
| 503 | `model_unavailable` | Ember 在运行，但没有可用的本地模型。旧对话仍可读 |
| 504 | `outcome_unknown` | 写操作已发出但没收到结果。可能已经执行，也可能稍后才执行。**不要自动重试**，重新读取后由用户决定 |

## 状态

`GET /status`，可每 15 秒左右轮询一次：

```json
{
  "dev_fixture": false,
  "core": {"state": "ok", "mode": "separated", "agents_isolated_from_each_other": true},
  "ember": {"state": "ok"},
  "model": {"state": "ok", "name": "example-model-q4"}
}
```

- `core.state`：`ok`、`unavailable`。不可用时 `mode` 和 `agents_isolated_from_each_other` 为 `null`。
- `ember.state`：`ok`、`unavailable`。
- `model.state`：`ok`、`loading`、`missing`（没有模型文件）、`unavailable`、`unknown`（Ember 不可用，无从得知）。`name` 可为 `null`。

核心不可用时此接口仍返回 200。每次都实际询问核心是否运行，不写审计。核心或 Ember 挂起时最迟约 10 秒返回，不占用其他请求的线程。

## 等待上限

核心挂起时，每个请求都在有限时间内结束，不会无限期等待。依据见[决策 026](DECISIONS.md)。

| 请求 | 核心没有运行 | 网关的最长时间 |
| --- | --- | --- |
| 读取 | 约 3 秒，请求途中停住约 6 秒 | 约 25 秒，读取对话约 33 秒 |
| 写入 | 约 3 秒 `core_unavailable`，已发出时约 6 秒 `outcome_unknown` | 约 57 秒 |
| `GET /status` | 约 3 秒 | 约 10 秒 |
| 发送消息，到第一个事件 | 约 3 秒 `core_unavailable`，消息没有存入 | 约 23 秒 |
| 事件流 | 约 6 秒内以扣留标记或 `error` 结束 | 不限总时长，每 15 秒至少一行保活注释 |

- 前端须有自己的、更长的上限：读 40 秒，写 65 秒，状态与登录 15 秒，发送消息到响应头 30 秒，事件流静默 45 秒。写入超过上限时按 `outcome_unknown` 处理。
- **不要用总时长判断事件流**。模型写作可以超过一分钟，保活注释仍在到达就表示一切正常。
- 超时、被替换或已取消的请求，其结果一律丢弃。
- 核心恢复后同一会话继续有效，重新读取即可，不需要重新登录。
- 新建和删除对话、发送消息时，Ember 收到了请求却没有答复，返回 504 `outcome_unknown`。

## 记忆

### 对象

```json
{
  "memory_id": "mem_0123456789abcdef0123456789abcdef",
  "version": 2,
  "current_version": 2,
  "scope": "project:demo",
  "kind": "decision",
  "title": "存储方案",
  "body": "项目决定采用本地存储",
  "evidence": "2026-12-30 讨论纪要（合成）",
  "occurred_at": "2026-12-30T10:00:00+08:00",
  "author": {"kind": "agent", "id": "agt_0123456789abcdef0123456789abcdef", "name": "agent-a"},
  "status": "agent_claim",
  "superseded_by": null,
  "created_at": "2026-12-30T20:00:00.000000Z"
}
```

- `status`：`agent_claim`（Agent 的说法）、`inference`（推断）、`user_confirmed`、`disputed`（所有者认为有误）、`unverified_import`（导入，未核实）。
- `superseded_by` 不为 `null` 时，该版本已被那个版本取代。
- `kind`：`event`、`fact`、`preference`、`decision`、`relation`、`project_context`、`goal`、`working`。
- `author.kind`：`owner`、`agent`、`import`。`name` 只有 Agent 才有，查不到时为 `null`。
- `evidence` 与 `occurred_at` 可为 `null`。
- **待办**：核心接受的 `occurred_at` 比浏览器能解析的更宽。页面遇到无法解析的值时原样显示。统一核心校验或规定格式留待以后处理，本轮不改核心。

### 接口

`GET /memories?q=&status=&scope=&kind=&limit=&cursor=`：各条的当前版本，新的在前。`q` 不超过 200 字，空格分隔的词须全部出现在标题或正文中，支持一两个字的中文。列表项没有 `body`、`evidence` 和 `occurred_at`，另有 `snippet`（命中处附近或开头的原文，约 80 字）：

```json
{
  "items": [{
    "memory_id": "mem_0123456789abcdef0123456789abcdef", "version": 2, "current_version": 2,
    "scope": "project:demo", "kind": "decision", "title": "存储方案",
    "snippet": "项目决定采用本地存储",
    "author": {"kind": "agent", "id": "agt_0123456789abcdef0123456789abcdef", "name": "agent-a"},
    "status": "agent_claim", "superseded_by": null, "created_at": "2026-12-30T20:00:00.000000Z"
  }],
  "next_cursor": null
}
```

`GET /scopes`：`{"items": [{"scope": "project:demo", "count": 3}], "next_cursor": null}`，供筛选使用。

`GET /memories/{id}`：完整对象。可加 `?version=1` 取旧版本。

`GET /memories/{id}/versions`：完整对象的列表，旧的在前，可分页。用户确认过的旧版本可能与 Agent 较新的说法并存，两者都要能看到。

`POST /memories`：新建，所有者写的内容直接为 `user_confirmed`。返回 201 与完整对象。`evidence` 和 `occurred_at` 可省略。`scope` 由小写字母、数字和 `: _ / -` 组成，不超过 100 字。`title` 不超过 200 字，`body` 不超过 65536 字，`evidence` 不超过 2000 字。

```json
{"scope": "project:demo", "kind": "fact", "title": "标题", "body": "正文"}
```

`PATCH /memories/{id}`：改出新版本，只需给出要改的字段，未给出的沿用 `expected_version` 的内容。`evidence` 或 `occurred_at` 设为 `null` 表示清除。`scope` 不能改。至少给出一个字段。返回新版本的完整对象，状态为 `user_confirmed`。旧授权仍只对应旧版本，不会延伸到新版本。

**编辑不会停掉旧版本上的授权。** 获准的 Agent 仍能读到旧内容，Ember 也会继续依据旧文字回答，直到授权到期或撤销。所以编辑成功后，界面应取 `GET /grants?memory_id=…&effective_state=active`，列出 `version` 小于新版本的授权，提供“撤销”和“改为分享新版本”（对新版本重新预览并批准，再撤销旧的）。

```json
{"expected_version": 2, "body": "项目决定采用本地加密存储"}
```

`POST /memories/{id}/confirm` 与 `POST /memories/{id}/dispute`：请求 `{"version": 2}`，返回该版本的完整对象。确认不等于分享，不产生任何授权。

`DELETE /memories/{id}`：返回 204。正文、历史和来源立即清除，相关授权停用，**不可撤销**。确认前可用 `GET /grants?memory_id=…` 列出受影响的授权。

## 授权

`GET /grants?effective_state=&memory_id=&agent_id=&limit=&cursor=`，新的在前：

```json
{
  "items": [{
    "grant_id": "grt_0123456789abcdef0123456789abcdef",
    "agent_id": "agt_0123456789abcdef0123456789abcdef",
    "agent_name": "ember",
    "memory_id": "mem_0123456789abcdef0123456789abcdef",
    "memory_title": "存储方案",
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

- `state` 是核心存储的值。`effective_state` 供显示：`active`、`expired`、`revoked`、`imported_inactive`（随数据导入，从未在此批准，不生效）。真正的判定始终在核心。
- `action`：`read` 只让该 Agent 自己读取。`disclose` 允许它把字段交给 `recipient`，例如它背后的模型。每个 Agent 要读到内容，两种都需要。
- `recipient` 为 `agent:<id>` 或 `provider:<名称>`。`recipient_name` 是可显示的名称。
- `memory_title` 是该记忆当前版本的标题，已删除时为 `null`。
- `fields` 取自 `title`、`body`、`kind`、`assertion_status`、`evidence`、`occurred_at`、`author`。

`POST /grants/{id}/revoke`，请求 `{}`，返回该授权的最新对象。返回时撤销已落盘，之后不会再交付。重复撤销无害。撤销不能撤回，也追不回已经交付的内容。

`GET /agents`：

```json
{
  "items": [{
    "agent_id": "agt_0123456789abcdef0123456789abcdef", "name": "ember", "status": "active",
    "model_provider": "provider:local-model", "is_ember": true, "purpose": "ember chat"
  }],
  "next_cursor": null
}
```

`status` 为 `active` 或 `disabled`。`model_provider` 为 `none`、`unknown` 或 `provider:<名称>`。`purpose` 是该 Agent 读取时会报出的用途，未设置时为 `null`。其余字段见 [Agents and proposals](#agents-and-proposals)。

### 由所有者主动分享

Ember 不知道、也不能得知未获准的记忆是否存在，所以往往提不出正确的申请。所有者可以从一条记忆出发，自己发起授权。每一项授权都要单独预览、单独批准。

`POST /grants/preview` 不改变任何东西，返回与访问申请相同的 `preview` 对象，其中 `access_request_id` 为 `null`：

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

- `purpose` 必须与 Agent 读取时报出的完全相同，否则授权不起作用。对 Ember 使用 `GET /agents` 给出的值。没有登记过的用途返回 404 `not_found`。
- `action` 为 `disclose` 时必须给出 `recipient`，为 `read` 时不给。
- `duration_seconds` 为 1 至 31622400（366 天）。

`POST /grants`：把预览中的 `proposal` 和 `digest` 原样送回，返回 201 与 `{"grant_id": "grt_…", "state": "active"}`。内容在预览后变了则返回 409 `conflict`。

要让 Ember 能用上一条记忆，需要两项授权：`action` 为 `read`，以及 `action` 为 `disclose` 且 `recipient` 为它的 `model_provider`。`fields`、`version`、`purpose` 应相同。界面可以在一屏中并列显示两份预览，但须让用户看清两个接收方，并分别调用两次 `POST /grants`。第一项批准后，第二份预览的 `digest` 可能失效而返回 409，因此应**批准一项后再取下一项的预览**。只批准其中一项时，Ember 读不到内容。`fields` 至少包含 `title`、`body` 和 `assertion_status`，Ember 才能显示来源的标题和状态。

## 访问申请

`GET /grant-requests`：未处理的申请，旧的在前。这里不含记忆内容。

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

`GET /grant-requests/{id}`：上述字段，另加 `preview`。用户批准前必须看到其中的接收方、字段内容、用途和到期时间。

```json
{
  "access_request_id": "acc_0123456789abcdef0123456789abcdef",
  "…": "其余字段同上",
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
    "content": {"title": "存储方案", "body": "项目决定采用本地存储"},
    "recipient_chain": [
      {"recipient": "agent:agt_…", "recipient_name": "ember", "covered_by": "this_approval"},
      {"recipient": "provider:local-model", "recipient_name": "local-model", "covered_by": "not_approved"}
    ],
    "digest": "64 位十六进制"
  }
}
```

- `recipient_chain` 列出会收到内容的每一方。`covered_by`：`this_approval`、`existing_grant`、`not_approved`（还需另行批准，在此之前读不到）。
- `preview` 为 `null` 时无法批准，例如申请的记忆不存在或已删除。此时只提供拒绝。
- `current_version` 大于 `proposal.version` 时，申请的是旧版本，应提示。

`POST /grant-requests/{id}/approve`：把预览中的 `proposal` 和 `digest` 原样送回，返回 `{"grant_id": "grt_…", "state": "active"}`。有效期从生成预览的时刻算起。409 `conflict` 表示记忆、Agent 或接收链在预览后变了，须重新取预览并让用户再看一次。

```json
{"proposal": {"…": "原样"}, "digest": "原样"}
```

`POST /grant-requests/{id}/deny`，请求 `{}`，返回 `{"access_request_id": "acc_…", "state": "denied"}`。

已被处理的申请返回 404 `not_found`。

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

## 审计

`GET /audit?actor=&result=&action=&memory_id=&grant_id=&limit=&cursor=`，新的在前。记录不可修改或删除，不含正文、标题、查询和凭据。查看审计本身也会产生一条记录。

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

- `actor` 筛选对应 `actor_kind`：`owner`、`agent`、`unknown`（没有证明身份）。
- `result`：`allowed`（操作完成）、`released`（内容已放行给传输层，不代表对方收到）、`denied`。
- `reason` 是固定原因码，例如 `grant_valid`、`no_read_grant`、`grant_revoked`、`grant_expired`、`version_not_granted`、`provider_not_approved`。未知的原因码原样显示。
- `claimed_actor_id` 不为空时，有人出示了该 Agent 的凭据但没有证明自己就是它，可能是凭据泄露。

## Ember

Ember 是一个普通 Agent，只能读到所有者批准给它的内容。网关只把用户输入的文字和对话标识交给它，不转交所有者读到的记忆、凭据或会话。对话由 Ember 服务保存。

Ember 不可用时本节接口返回 503 `ember_unavailable`，页面其余部分照常工作。

`GET /ember/conversations`，最近更新的在前：

```json
{
  "items": [{
    "conversation_id": "conv_0123456789abcdef0123456789abcdef",
    "title": "和 Ember 的聊天",
    "created_at": "2026-12-30T20:00:00.000000Z",
    "updated_at": "2026-12-30T20:05:00.000000Z",
    "busy": false
  }],
  "next_cursor": null
}
```

`POST /ember/conversations`，请求 `{}`，返回 201 与同样的对象。

`GET /ember/conversations/{id}`：上述字段，另加 `messages`，旧的在前：

```json
{
  "conversation_id": "conv_0123456789abcdef0123456789abcdef",
  "title": "和 Ember 的聊天",
  "created_at": "2026-12-30T20:00:00.000000Z",
  "updated_at": "2026-12-30T20:05:00.000000Z",
  "busy": false,
  "messages": [
    {
      "message_id": "msg_0123456789abcdef0123456789abcdef", "role": "user",
      "created_at": "2026-12-30T20:04:00.000000Z", "withheld": false, "text": "存储方案定了吗"
    },
    {
      "message_id": "msg_1123456789abcdef0123456789abcdef", "role": "assistant",
      "created_at": "2026-12-30T20:05:00.000000Z", "withheld": false,
      "text": "模型生成的回答", "stop_reason": "complete",
      "sources": [{
        "memory_id": "mem_0123456789abcdef0123456789abcdef", "title": "存储方案",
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

- 只给出最近的约 20 轮。`before` 不为 `null` 时，用 `?before=<该值>` 取更早的一段，放在已有消息前面。
- `title` 是用户在该对话中的第一句话，未发言时为空串。
- `withheld` 为 `true` 时没有 `text`、`sources` 和标题。`reason` 为 `sources_withdrawn`（某个来源已撤权、过期、删除，或 Ember 已可读到它的新版本，存储的回答已擦除，重新授权也不恢复）、`core_unavailable`（暂时无法核对，核心恢复后重新读取可能再次出现）或 `made_before_upgrade`（[见上](#answers-of-ember-from-before-phase-3)）。界面不保留先前显示过的文字。
- `sources` 是 Ember 实际读到的记忆，由服务记录，不是模型自称的引用。没有时为 `[]`。`title` 和 `status` 在 Ember 未获准读取相应字段时为 `null`。`scope` 由网关经所有者通道补上，查不到时为 `null`，它不会传回给 Ember。
- 来源中有未经所有者确认的记忆时，`text` 末尾有服务加上的固定段落，如 `At least one source is unconfirmed.`。它按读取时的状态生成，不是模型写的，条件和措辞见 [EMBER_IPC](EMBER_IPC.md)。页面当作普通文字显示。
- `stop_reason`：`complete`、`length`（达到长度上限）、`cancelled`、`error`。

`DELETE /ember/conversations/{id}` 返回 204，不可撤销。

`POST /ember/conversations/{id}/cancel`，请求 `{}`，返回 `{"cancelled": true}`。没有正在进行的一轮时为 `false`。

### 发送消息与事件流

`POST /ember/conversations/{id}/messages`，请求 `{"text": "存储方案定了吗"}`，1 至 4000 字。用 `fetch` 读取响应体，不用 `EventSource`。

开始前的失败是普通 JSON 错误，例如 409 `conversation_busy`、503 `model_unavailable`。开始后状态码为 200，`Content-Type: text/event-stream; charset=utf-8`。每个事件为一行 `event:`、一行 `data:`（单行 JSON 对象）和一个空行。以 `:` 开头的行是保活注释，忽略即可。

| 事件 | `data` | 说明 |
| --- | --- | --- |
| `status` | `{"status": "searching"}` | `queued`、`loading_model`、`searching`、`generating`、`checking`（回答已写好，正在核对来源仍获准）。未知值显示为“处理中” |
| `tool_call` | `{"call_id": "c1", "tool": "memory_search", "state": "finished", "result_count": null, "error": null}` | 同一 `call_id` 先为 `started`，后为 `finished` 或 `failed`。`error` 是原因码。`result_count` 恒为 `null`，生成期间不透露找到几条，**不能**显示成“没有找到” |
| `sources` | `{"sources": [来源对象]}` | 完整列表，紧接在 `done` 之前，与 `done.message.sources` 相同。没有来源或回答被扣留时不发 |
| `delta` | `{"text": "…"}` | 追加到当前回答。**依赖记忆的回答一个也没有**，它在最后一次核对后整段随 `done` 到达。只有不依赖任何记忆的回答才逐段发出 |
| `done` | `{"message": {助手消息对象}}` | 正常结束，包括取消 |
| `error` | `{"code": "model_unavailable", "message": "…"}` | 异常结束。另有 `ember_unavailable`、`core_unavailable`、`timeout`、`internal_error` |

- `done` 与 `error` 恰好出现一个，之后没有事件。连接断开而两者都没有时，按 `ember_unavailable` 处理，并重新读取对话。
- `done.message` 是最终结果，**替换**已显示的增量。它可能为 `withheld`，例如生成过程中授权被撤销，此时清除已显示的文字。收到 `error` 时同样丢弃未完成的文字，以重新读取的对话为准。
- 关闭页面或中止 `fetch` 会取消这一轮。
- 推理在本机 CPU 上进行，首字可能要等几十秒，须显示进度并允许取消。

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
data: {"sources":[{"memory_id":"mem_…","title":"存储方案","version":1,"status":"agent_claim","scope":"project:demo"}]}

event: done
data: {"message":{"message_id":"msg_…","role":"assistant","created_at":"…","withheld":false,"text":"……","stop_reason":"complete","sources":[{"memory_id":"mem_…","title":"存储方案","version":1,"status":"agent_claim","scope":"project:demo"}]}}
```

Ember 不知道有哪些读不到的记忆，所以不会自行提出访问申请，只会说没有找到。由所有者从记忆出发分享，见[由所有者主动分享](#由所有者主动分享)。`/grant-requests` 用于其他 Agent 的申请。批准只能在授权界面进行，不能由聊天内容触发。

## 后端就绪前的开发

`tools/web_fixture.py` 是**开发用假服务**，只依赖标准库，数据写死在内存中，重启即还原：

```sh
python3.11 tools/web_fixture.py --web ./web --port 8788
```

它实现本文全部接口、错误码和安全响应头。每个响应带 `X-Hearth-Fixture: 1`，`/session` 与 `/status` 的 `dev_fixture` 为 `true`，前端应据此显示醒目的假数据标记。它的聊天文字以“[FAKE SERVICE]”开头，**不是模型推理**，不能用于演示或验收。演示的启动命令不包含也不能启动它。它与真实网关用同一组模式检查，见 `tests/web_contract.py`。

| 用途 | 方法 |
| --- | --- |
| 登录 | 固定登录码 `F1XT-F1XT-F1XT-F1XT-F1XT`，可重复使用 |
| 各部分不可用 | `--core down`、`--ember down`、`--model missing`、`--model loading` |
| 版本冲突 | `PATCH` 时给出旧的 `expected_version` |
| 预览后有变化 | 取预览后先编辑同一条记忆，再批准，返回 409 |
| 收回的回答 | 消息中含 `/withheld` |
| 流中出错、流中断开 | 消息中含 `/error`、`/drop` |
| 慢速、可取消 | 消息中含 `/slow` |
| 没有找到来源 | 消息中含 `/denied` |
| 会话失效 | `--session-seconds 60` |
