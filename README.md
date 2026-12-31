# Hearth

*A home for your digital self.*

Hearth 是由个人拥有、可自托管的本地优先个人服务器项目。用户可以更换模型和 Agent，保留自己的数据、记忆、身份和应用。

**当前为 Phase 3 开发版，仅限合成数据**。独立核心进程独占数据库，MCP 服务、所有者命令和本机网页入口经两个受限 Unix 套接字访问它。[本机演示](docs/DEMO.md)用一个命令启动。核心与 Agent 用同一系统用户运行时，[Agent 仍可直接读取数据库](docs/SECURITY.md)。未收到 Hearth-Spaces.html。开源是目标，许可证待选。

## Phase 3: two agents, one memory

Two MCP clients can share one Hearth. One proposes something worth keeping. You correct, approve or reject it, and share one exact version with
the other, which finds and cites it in a new session. Nothing is shared by itself, and you can withdraw it at any time. That stops new access. It
does not take back what a client already received.

```sh
python3.11 -m venv .venv && .venv/bin/pip install -e .
./hearth-demo start                               # prints the address and a sign-in code
./hearth-demo disconnect notes-agent              # the sample agent has one of the two places
./hearth-demo connect laptop --provider provider:example --purpose "project work" --propose-scope project:demo
./hearth-demo client-config laptop --client claude-code
```

Then follow [Connect your own MCP client](docs/MCP.md). If you have used Hearth before, read [Upgrade to Phase 3](docs/UPGRADE.md) first: every
approval has to be given once more. What was tested is in the [roadmap](docs/ROADMAP.md#phase-3--outside-mcp-clients).
With a real model that is one small model in one client and a few questions. Other models and clients are still open.

## 阅读顺序

- [愿景](docs/VISION.md) 与 [产品需求](docs/PRD.md) 定义体验和边界。
- [路线与验收](docs/ROADMAP.md) 列出下一步可复现的测试场景。
- [架构](docs/ARCHITECTURE.md) 与 [安全](docs/SECURITY.md) 描述预期数据流和信任边界。
- [IPC 契约](docs/IPC.md) 规定核心与客户端之间的接口。
- [Ember 接口](docs/EMBER_IPC.md) 规定网关与 Ember 之间的接口，以及本地模型的安装和启动。
- [隔离环境](docs/ISOLATION_ENV.md) 说明如何在用户命名空间中以不同 uid 运行核心、所有者命令和 Agent。
- [网页接口](docs/WEB_API.md) 规定浏览器与本机网关之间的接口，供前端开发。
- [数据适配器](docs/DATA_ADAPTERS.md) 说明 Markdown 扫描规则和包格式。
- [决策](docs/DECISIONS.md) 区分约束、技术建议和实验结果，[调研](docs/RESEARCH.md) 提供依据。
- [Phase 1.5 isolation environment](docs/ISOLATION_ENV.md) documents the unprivileged synthetic verification layout, socket contract assumptions, and permission-separation checks.
- [本机演示](docs/DEMO.md) 说明如何启动、停止和查看。
- [Connect your own MCP client](docs/MCP.md): register an agent, configure a client, share, withdraw, troubleshoot.
- [Upgrade to Phase 3](docs/UPGRADE.md): every approval has to be given once more.
- [MCP design](docs/MCP_DESIGN.md): who receives what, and the limits.

## 安装与测试

需要 Python 3.11。在仓库根目录运行。

```sh
python3.11 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/mypy
.venv/bin/ruff check src tests isolation tools
```

## 只试用核心

要在浏览器中聊天和管理记忆，按[本机演示](docs/DEMO.md)操作。**本节的命令只启动核心**，没有网页、登录码和模型，数据目录也与演示无关。

每个终端都先进入仓库根目录并启用环境，新开的终端不会继承：

```sh
. .venv/bin/activate
```

数据库、套接字和凭据放在仓库外，数据目录与运行目录不能互相包含，两者的上级目录不能被其他用户写入。凭据只写入新建的 0600 文件，不在终端显示。

```sh
mkdir -m 700 ~/hearth-demo
hearth-core init --data-dir ~/hearth-demo/data --credential-out ~/hearth-demo/owner.credential
hearth-core serve --mode single-user --data-dir ~/hearth-demo/data --runtime-dir ~/hearth-demo/run
```

`serve` 在前台运行，出现 `hearth-core: ready` 后可用，按 Ctrl-C 或发送 SIGTERM 停止。在另一个终端同样启用环境后操作：

```sh
export HEARTH_OWNER_SOCKET=~/hearth-demo/run/owner/owner.sock
export HEARTH_OWNER_CREDENTIAL_FILE=~/hearth-demo/owner.credential
hearth-owner purpose-add "project handover"
hearth-owner agent-add --name agent-a --provider none \
  --propose-scope project:demo --credential-out ~/hearth-demo/agent-a.credential
```

`--mode single-user` 不隔离 Agent，`hearth-owner status` 会显示当前模式及其含义。各 Agent 使用不同系统用户时用 `--mode separated`，并由所有者登记每个 Agent 的 uid，见 [IPC 契约](docs/IPC.md)。

`none` 表示没有声明接收方，这个 Agent 只能提案，读不到任何内容。用 `hearth-mcp config` 打印客户端的配置，步骤见 [MCP](docs/MCP.md)。每个 Agent 用自己的凭据文件，不要把所有者凭据交给 Agent。

**从 Phase 1 升级。** 数据库文件须名为 `hearth.db`，把它所在目录作为 `--data-dir`，数据不变，结构自动迁移并先备份。`serve` 现在必须给出 `--mode`。`HEARTH_DB`、`--db` 和 `hearth-owner init` 已移除。核心停止时可用 `hearth-core migrate` 单独执行迁移，`serve` 启动时也会执行。

登记时加上 `--may-request-access` 的 Agent 可以用 `access_request` 提出申请，所有者用 `hearth-owner requests` 查看，用 `hearth-owner grant-approve --request <id>` 核对后输入 `approve` 批准，用 `hearth-owner grant-revoke <id>` 撤销。其余命令见 `hearth-owner --help`。
