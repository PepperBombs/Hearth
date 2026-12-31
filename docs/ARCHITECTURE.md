# 架构

本文是设计建议。Phase 1 至 3 已实现的部分与差异如下，其余尚未实现。

| 模块 | 职责 | 进程 |
| --- | --- | --- |
| `contracts.py`、`protocol.py`、`methods.py`、`wire.py` | 共享类型、帧、方法允许清单、描述符收发 | 两侧 |
| `core_cli.py`、`runtime.py`、`server.py` | 启动、锁、目录检查、连接与关停 | 核心 |
| `gate.py`、`dispatch.py` | 串行关口，参数校验与方法分派 | 核心 |
| `storage.py`、`migrations/` | 连接、写事务和结构迁移 | 核心 |
| `core.py`、`policy.py`、`audit.py` | 认证、授权判定、审计 | 核心 |
| `agent_service.py`、`owner_service.py` | Agent 与所有者各自可做的事 | 核心 |
| `proposals.py` | Agent 的提案、冲突提示和所有者的决定，与记忆分开存放 | 核心 |
| `matching.py` | 按词比对文字，核心与 Ember 共用 | 核心，Ember |
| `transfer.py`、`integration.py` | 导入比对、快照、对描述符调用适配器 | 核心 |
| `client.py`、`mcp_server.py`、`owner_cli.py` | 薄客户端，不导入存储模块 | 客户端 |
| `client_config.py` | 打印 MCP 客户端的配置，见 [MCP](MCP.md) | 客户端 |
| `ember/agent.py`、`memory.py`、`store.py` | 工具循环、经 Agent 通道读取、只存引用的对话库 | Ember |
| `ember/server.py`、`client.py`、`sockets.py` | 网关与 Ember 的接口，见 [EMBER_IPC](EMBER_IPC.md) | Ember |
| `ember/inference.py`、`inference_cli.py`、`setup.py` | 推理服务的客户端、启动器和固定版本的安装 | Ember，推理服务，安装时 |
| `web/app.py`、`login.py`、`static.py` | HTTP 入口的检查与路由、登录码与会话、静态文件，见 [WEB_API](WEB_API.md) | 网关 |
| `web/owner.py`、`web/ember.py` | 所有者通道与 Ember 套接字的客户端 | 网关 |
| `isolation/demo.py` | 启动、检查和停止全部服务，登记外部客户端并以其 uid 启动 `hearth-mcp`，见 [DEMO](DEMO.md) | 监督进程，客户端 |
| `adapters/` | 文件读写 | 核心，所有者命令只用其打开和发布文件的函数 |

```text
hearth-owner ── owner.sock ─┐
                            ├→ hearth-core → 认证 → 授权 → 审计 → SQLite
hearth-mcp ──── agent.sock ─┘        └ 串行关口：复核、审计、写出响应

浏览器 ── 127.0.0.1 ── hearth-web ─┬─ owner.sock ──→ hearth-core
                                   └─ ember.sock ──→ hearth-ember ─┬─ agent.sock ─────→ hearth-core
                                                                   └─ inference.sock ─→ 本地模型
```

**已实现。** 核心独占 SQLite，接口见 [IPC 契约](IPC.md)。每个连接一个线程，全部事务经过同一个串行关口，所有者优先。Phase 1 中 stdio 进程直接打开数据库的临时偏离已移除，没有回退路径。Phase 2 的网关是所有者通道的又一个薄客户端，不自行判断权限。Ember 是普通 Agent，网关只交给它用户的文字和对话标识。Phase 3 的外部 MCP 客户端走同一条 `hearth-mcp` 路径，没有另设套接字或权限判断，见 [MCP_DESIGN](MCP_DESIGN.md)。

**部分验证。** 核心以 `single-user` 或 `separated` 模式启动。分离模式把每个 Agent 绑定到一个 uid，绑定存于 `agent_uids` 表，由 `core.py` 在每个事务内核对。套接字模式、属组和对端 uid 按分离部署配置，已在用户命名空间内以不同 uid 验证。真实宿主账户下的部署未验证，条件见[决策 010](DECISIONS.md)。

其他差异：未实现幂等键、置信度、敏感级、记忆有效期、同步游标和附件。没有索引或其他衍生数据。

以下为目标设计。先用模块化单体，一套核心用例服务统一执行策略。数据和审计能在同一本地事务中落盘。非可信代码在单体之外运行。只有出现资源争用或独立故障域需求才考虑拆分服务。

```text
Owner UI ── trusted approval ─┐
Local MCP bridge ────────────┼→ Identity → Policy / Use cases → Memory + Audit → SQLite
Source importer / Jobs ──────┘                   ↓
                                   Delivery gate → Recipient
```

## 接口与边界

先定义版本化请求、响应和错误，再做传输。可信启动器将本地 stdio 桥绑定到已登记身份，经受限本地 IPC 访问核心。调用参数不能声明自身身份。入口共享请求 ID、目的和幂等键，受限主体无法枚举资源。

| 用例 | 约束 |
| --- | --- |
| memory.write / update | 仅所有者。写入来源、版本和认定状态，更新携带预期版本，冲突不覆盖。Agent 只能提案，见[决策 029](DECISIONS.md) |
| memory.get / search | 限定对象、字段、目的、接收方和结果预算，走同一交付检查 |
| grant.issue / revoke | 仅所有者通道，校验审批内容和当前版本，撤销幂等 |
| source.import / archive.export | 授权目录内只读导入，导出单独授权，归档格式带版本与完整性清单 |

MCP 仅暴露获准的业务工具。后台任务每次执行重验身份和授权。未来模型、记忆引擎、协议和 Spaces 通过适配器接入，禁止直接拿数据库句柄。跨人任务通过 A2A 的适用性延后验证。

## 数据生命周期

- Source 保存原始对象引用、来源主体、采集时间、修订和内容摘要。Markdown 以来源 ID、规范相对路径和内容摘要识别重放。原文始终作为不可信输入。
- Memory 与 Revision 分离稳定 ID 和版本。内容类型含事件、事实、偏好、决定、关系、项目背景、目标和临时工作记忆。另存生成方式、认定状态、证据引用、发生时间、置信度、范围、敏感级、可见范围和有效期。用户陈述、AI 推断和外部记录可描述同类内容。
- 同步游标随成功写入推进。历史版本关联替代关系，矛盾候选并存。临时层到期清除，长期层显式修订，原始层按来源保留策略处理。摘要、向量和索引必须可重建，记录完整依赖。
- Grant、撤销状态和 Audit 持久化。领域变更、索引更新或失效标记、审计原子提交。迁移先备份，失败停止写入，按恢复流程复核授权。
- 建议本地磁盘 SQLite，按授权集合检索。初期可先对允许的记录做精确扫描，确认分词和隔离后再启用分区 FTS5。禁止全库取前 K 再过滤。向量引擎必须能限制候选范围并支持删除，否则不用。
- 迁移建议使用带版本的 JSONL、附件和清单。导入先校验结构、引用和冲突，再事务落盘；凭据不随包迁移。恢复与撤权见[安全设计](SECURITY.md)。
