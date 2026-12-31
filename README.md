# Hearth

*A home for your digital self.*

Hearth 是由个人拥有、可自托管的本地优先个人服务器项目。用户可以更换模型和 Agent，保留自己的数据、记忆、身份和应用。

**当前为 Phase 1 开发版**。本地记忆存储、授权、审计、stdio MCP 服务、所有者命令以及 Markdown 和可迁移包的导入导出可以运行，仅限合成数据。没有 UI、常驻服务和进程隔离，[同一系统用户下的 Agent 可直接读取数据库](docs/SECURITY.md)。未收到 Hearth-Spaces.html。开源是目标，许可证待选。

## 阅读顺序

- [愿景](docs/VISION.md) 与 [产品需求](docs/PRD.md) 定义体验和边界。
- [路线与验收](docs/ROADMAP.md) 列出下一步可复现的测试场景。
- [架构](docs/ARCHITECTURE.md) 与 [安全](docs/SECURITY.md) 描述预期数据流和信任边界。
- [数据适配器](docs/DATA_ADAPTERS.md) 说明 Markdown 扫描规则和包格式。
- [决策](docs/DECISIONS.md) 区分约束、技术建议和实验结果，[调研](docs/RESEARCH.md) 提供依据。

## 安装与测试

需要 Python 3.11。在仓库根目录运行。

```sh
python3.11 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/mypy
.venv/bin/ruff check src tests
```

## 试用

数据库和凭据放在仓库外。凭据只写入新建的 0600 文件，不在终端显示。

```sh
export PATH="$PWD/.venv/bin:$PATH"
mkdir -m 700 ~/hearth-demo
export HEARTH_DB=~/hearth-demo/hearth.db
export HEARTH_OWNER_CREDENTIAL_FILE=~/hearth-demo/owner.credential
hearth-owner init --credential-out "$HEARTH_OWNER_CREDENTIAL_FILE"
hearth-owner purpose-add "project handover"
hearth-owner agent-add --name agent-a --provider none \
  --write-scope project:demo --credential-out ~/hearth-demo/agent-a.credential
```

让 MCP 客户端以 stdio 启动 `hearth-mcp`，并设置 `HEARTH_DB` 和 `HEARTH_AGENT_CREDENTIAL_FILE`。每个 Agent 用自己的凭据文件，不要把所有者凭据交给 Agent。

Agent 可以用 `access_request` 提出申请，所有者用 `hearth-owner requests` 查看，用 `hearth-owner grant-approve --request <id>` 核对后输入 `approve` 批准，用 `hearth-owner grant-revoke <id>` 撤销。其余命令见 `hearth-owner --help`。
