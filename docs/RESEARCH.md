# 公开资料与实现核对

2026-12-30。按公开文档和源码抽读，链接指向可变的上游版本。未运行第三方 Agent、评测召回质量或验证其安全性。采纳依赖前需固定版本、复查许可证和维护状态。

| 对象与证据 | 可观察行为或代码 | Hearth 的取舍 |
| --- | --- | --- |
| [Meta Muse 与 Spaces](https://about.fb.com/news/2026/11/introducing-spaces-customize-muse-app/) · [帮助中心](https://www.meta.com/help/superintelligence/2074655449783957/) | 描述需求生成小应用，能重新打开、修改和加入导航 | Chat 承载创建，用户控制固定。生成与隔离实现未核实 |
| [Muse Network](https://about.fb.com/news/2026/12/muse-network-connect-your-muses-and-get-more-done-together/) | 用户选择连接对象、共享内容和批准交互 | 双方独立批准，连接关系本身不授予数据访问。未核实内部协议 |
| [Pachat](https://pachat.ai/) | 多 Agent 群聊和受监督私聊 | 借鉴可见的委派记录，默认只面对 Ember。未核实内部实现 |
| [Hermes](https://nousresearch.github.io/hermes-agent/docs/) · [memory_tool](https://raw.githubusercontent.com/NousResearch/hermes-agent/main/tools/memory_tool.py) | 会话开始将个人资料和笔记作为固定快照加入提示 | 借鉴可编辑记忆。撤权无法清除已发快照，每次重建上下文需重审 |
| [OpenClaw](https://docs.openclaw.ai/) · [agent-scope](https://raw.githubusercontent.com/openclaw/openclaw/main/src/agents/agent-scope.ts) | 网关连接多个渠道，按 Agent 解析执行配置和模型 | 独立登记 Agent 和模型接收方，不能依赖配置分组实现隔离 |
| [Orca](https://orca.dev/) · [dispatch](https://raw.githubusercontent.com/stablyai/orca/main/src/cli/orchestration/dispatches/dispatch-handlers.ts) | 支持独立工作树，派发处理器解析发送方和目标 | 记录委派链，工作树不能隔离个人数据 |
| [Hindsight](https://github.com/hindsightai/hindsight/blob/main/hindsight-docs/docs/developer/retain.md) · [引擎](https://raw.githubusercontent.com/hindsightai/hindsight/main/hindsight-api-slim/hindsight_api/engine/memory_engine.py) | 写入可带叙述背景，提供 retain、批处理和 recall | 将来源和说话人分开保存，延后评估提取开销 |
| [Mem0](https://github.com/mem0ai/mem0/blob/main/docs/core-concepts/memory-operations/add.mdx) · [Memory](https://raw.githubusercontent.com/mem0ai/mem0/main/mem0/memory/main.py) | 平台文档描述对话事实提取，开源 Memory 封装存储操作 | 提取结果先作为候选，外发前独立审批。需验证删除传播 |
| [Letta](https://docs.letta.com/configuration/memory) · [MemFS 策略](https://raw.githubusercontent.com/letta-ai/letta-code/main/src/headless-memfs-policy.ts) | Git 支持的可编辑记忆，区分临时会话和子 Agent | 借鉴工作记忆生命周期。个人记忆不入项目 Git，避免历史残留 |
| [MCP 授权](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) · [Python Server](https://raw.githubusercontent.com/modelcontextprotocol/python-sdk/main/src/mcp/server/lowlevel/server.py) | HTTP 传输授权与服务端请求处理分层 | Phase 1 用本地 stdio 工具适配，身份由可信启动器绑定，逐条授权仍由核心执行 |
| [A2A 任务](https://a2a-protocol.org/latest/topics/life-of-a-task/) · [任务存储](https://raw.githubusercontent.com/a2aproject/a2a-python/main/src/a2a/server/tasks/inmemory_task_store.py) | 支持等待输入和终态，内存实现按所有者组织任务 | Phase 5 再评估，持久化任务、幂等重试和跨人披露审批由 Hearth 保证 |
