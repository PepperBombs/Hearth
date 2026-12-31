# 交付与验收

Phase 0 至 2 的实现状态见各节，Phase 3 见 [Outside MCP clients](#phase-3--outside-mcp-clients)，其余阶段均未实现。每阶段保留可复现输入、步骤、观察结果及失败记录。

## Phase 0 · 初始化

独立 main 仓库，文档链接可达，检查提交差异与工作树，无远程配置。无原型时记录缺口。

## Phase 1 · Personal Server Core

先交付一条离线端到端路径。以合成数据、真实磁盘库、两个独立本地 MCP 客户端和独立所有者操作执行，不依赖 LLM。

1. A 写入项目决定 D 的版本 1。预置仅所有者可见的私人记录 P。B 初始无法读取两者。
2. 所有者批准 B 为项目交接读取 D 的指定字段并向 B 交付。A 自批失败。
3. B 在新会话中读到准确的授权字段及版本，核对允许审计。
4. B 按 ID、关键词、列表和分页均无法发现 P。加入或移除 P 时，命中数、排序、片段与错误响应保持一致。
5. 所有者撤销授权，等待撤销提交成功。
6. B 原会话与新会话均被拒绝。检索后暂停、撤权再交付也须拒绝。缓存、衍生摘要及重试任务均不可绕过，核对拒绝审计。
7. 重启同一数据目录，所有者仍能读取 D，B 仍被拒绝，版本、审计和撤销记录完整。另测有效授权跨普通重启保留。

阶段完成还须验证 Markdown 重复导入不重复写入，越界路径失败，更新冲突可追溯，新版本、过期、错误目的和新增模型商均不能复用旧授权。验证中文短词检索、授权导出和空库导入往返、删除后历史与索引及受管导出不可见、旧备份恢复不复活授权或自动交付。真实数据启用前另过[隔离要求](SECURITY.md)。

**状态。** 第 1 至 7 步已由 `tests/test_e2e.py` 以真实磁盘库、独立核心进程、两个套接字和 MCP stdio 会话验证，更新冲突、过期、目的、模型商、中文短词、Markdown 重复导入、空库往返和删除后不可带回也有测试。以下未完成：

- 衍生摘要与后台重试不存在，第 6 步中对应部分未验证。
- 删除不会清除已导出的包。
- 旧备份的完整恢复与隔离区未实现，仅验证了导入不激活旧授权。
- 未用真实 MCP 客户端产品、其他架构或大数据量验证。

**Phase 3 起的变化。** 第 1 步中 A 不再直接写入，而是提案，由所有者批准。第 2 步须批准两项：读取，以及向 B 的模型商披露。上述测试已按此修改。

## Phase 1.5 · 核心进程隔离

核心进程独占数据库，MCP 桥与所有者命令只经各自的受限套接字访问，断开后不回退。接口见 [IPC 契约](IPC.md)。

**已实现并测试。** Phase 1 的七个步骤经真实核心、套接字和 MCP stdio 重新验证。`tests/test_ipc.py` 覆盖通道、身份、帧、描述符、授权条件、撤销和审计失败，`tests/test_core_process.py` 覆盖启动检查、单实例、崩溃、重启和丢失的响应，`tests/test_client_isolation.py` 证明客户端从不打开数据库。

上述测试都以同一系统用户运行，只证明进程分离。`tests/test_isolation_real.py` 另在非特权用户命名空间中，以四个不同 uid 运行真实的核心、所有者命令和两个 MCP 桥，重做七个步骤，并验证系统拒绝 Agent 的越权访问，核心拒绝错误、被调换和 uid 不符的凭据，改绑使会话失效，见[隔离环境](ISOLATION_ENV.md)。

**未验证。** 真实宿主账户、实际的 Agent 产品和两个以上的 Agent。真实数据仍被禁止，见[决策 010](DECISIONS.md)。

## Phase 2 · Ember 服务

Ember 作为普通 Agent，用真实的本地模型检索获准的记忆并带来源回答，对话跨重启保留。接口见 [EMBER_IPC](EMBER_IPC.md)，取舍见[决策 020 至 024、027、028](DECISIONS.md)。

`tests/test_ember_agent.py` 以真实核心和**替身模型**覆盖授权缺一、撤销、过期、删除、改动、生成中撤销、核心中断、重启与取消。`tests/test_ember_release.py` 核对撤销提交后没有新放行的文字，以及取消、出错和核心中断时不泄出扣住的内容。`tests/test_ember_notices.py` 核对未确认来源的说明，`tests/test_ember_partial.py` 核对部分匹配时告诉模型的内容。`tests/test_ember_service.py` 覆盖套接字、进程和安装校验。`tests/test_ember_real.py` 以真实模型、真实核心和各自的 uid 验收，须指明模型目录，否则显示跳过，按未验证计：

```sh
HEARTH_EMBER_MODEL_DIR=<模型目录> python -m pytest tests/test_ember_real.py -s
```

**未验证。** 真实宿主账户、其他架构、长时间运行、大量记忆下的检索质量，以及模型回答的正确率。

## Phase 2 · 本机网页入口与演示

网页网关把所有者通道和 Ember 接到浏览器，契约见 [WEB_API](WEB_API.md)，启动见 [DEMO](DEMO.md)，取舍见[决策 016 至 018 和 026](DECISIONS.md)。

- `tests/test_web_gateway.py`：真实网关与核心，Ember 以替身代替，只验证协议。覆盖登录、两个秘密、来源检查、分页、分享、撤销、错误和断开。
- `tests/test_web_browser.py`：真实的无界面 Chrome，验证 Cookie、标签页、CSP 和其他端口。使用最小页面，不是正式前端。
- `tests/test_demo_page.py`：正式前端经真实 Chrome 走完七步、重启、等待与取消、生成期间撤销、核心不可用和较早的消息，由演示命令启动全部服务。除第一项外都需要真实模型。
- `tests/test_core_hang.py`、`tests/test_core_hang_page.py`：冻结真实核心或网关，核对每条路径的等待上限、扣留、写入结果不明、恢复和资源，后者用正式前端和真实 Chrome。模型是**替身**。
- `tests/frontend/*.test.mjs`：前端对 `tools/web_fixture.py` 的检查，**不涉及真实服务**，覆盖布局、键盘、错误状态和界面全为英文。
- `tests/test_demo.py`：以一个命令启动各自 uid 的真实服务，覆盖没有模型、重启、强行杀死、启动失败和中断的首次启动。
- `tests/test_demo_real.py`：经网页入口用真实模型重做上述七步，A 是经 MCP 提案、由所有者批准的示例 Agent，B 是 Ember。另以中英文互问预置数据，核对回答的语言、事实、未经确认的标注和找不到的情形。须指明模型目录，否则跳过，按未验证计。

```sh
HEARTH_EMBER_MODEL_DIR=<模型目录> python -m pytest tests/test_demo_real.py
```

**未验证。** 真实宿主账户、Chrome 以外的浏览器、长时间运行，以及从另一台电脑经 SSH 转发的实际使用。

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

## 后续里程碑

| 阶段 | 最小验证 |
| --- | --- |
| 2 Ember | 用获准的真实模型跨会话引用可溯源决定，切换模型保留记忆，拒绝外发时无调用，敏感工具等待批准 |
| 3 Spaces | 从未预设需求生成可交互应用，重启保留状态，对话修改后数据可迁移，越界访问失败 |
| 4 持续学习 | 授权源增量同步可断点恢复，重复事件不重复入库，冲突推断待确认，撤权后不再同步或建议 |
| 5 Agent Network | 两台独立实例仅交换批准的空闲时段，支持异步进度、人工介入和失败恢复，重试不重复执行，任一方撤销阻止后续披露 |
