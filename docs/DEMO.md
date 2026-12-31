# 本机演示 · 启动、停止与查看

2026-12-30 · 使用说明。只含合成数据，禁止放入真实个人数据，见[决策 010](DECISIONS.md)。

## 准备

需要 Python 3.11，以及[隔离环境](ISOLATION_ENV.md)所列的非特权用户命名空间条件。演示的版本就是当前检出的提交，用 `git log -1 --oneline` 查看。首次在仓库根目录执行：

```sh
python3.11 -m venv .venv && .venv/bin/pip install -e .
```

聊天需要本地模型，另行安装一次，约 3 GB，需要联网：

```sh
.venv/bin/hearth-ember setup --model-dir ~/.local/share/hearth-ember/model
```

启动器从不下载。没有模型时其余功能照常，它会给出这条命令，见[确认能否聊天](#确认能否聊天)。装好模型后须停止并重新启动。

### 目录须能被隔离进程进入

各服务以别的 uid 运行，数据目录和模型目录的**每一级上级目录**都要允许其他用户进入（`x` 权限），用 `namei -l <目录>` 逐级查看。默认的两个目录都在家目录下，家目录为 700 时，数据目录会使启动报错 `is not searchable by other users`，模型目录会使模型显示为 `missing`，即使已经装好。

**不要为此放宽家目录的权限。** 在家目录和仓库之外选一个自己可写、其他用户可进入的专用目录，数据和模型都放在它下面：

```sh
BASE=<专用目录的绝对路径>                    # 每一级都有 x 权限
.venv/bin/hearth-ember setup --model-dir "$BASE/model"
./hearth-demo --home "$BASE/demo" start --model-dir "$BASE/model"
```

`--home` 指向尚不存在的目录，由启动器创建，预先建好的空目录会被拒绝。安装和启动用同一个模型目录。`/tmp` 符合权限要求，但其中的内容可能在重启后被清除，不宜存放模型。

## 命令

| 命令 | 作用 |
| --- | --- |
| `./hearth-demo start` | 在后台启动全部服务，就绪后打印地址和登录码 |
| `./hearth-demo status` | 逐个询问各服务。全部正常时退出码为 0，部分不可用为 1，未运行为 3。`--json` 供程序读取 |
| `./hearth-demo login-code` | 签发新登录码（页面上的 “Sign-in code”），用于新标签页，不影响已登录的标签页 |
| `./hearth-demo stop` | 停止全部服务，确认没有遗留进程。数据保留 |
| `./hearth-demo reset --yes` | 删除演示数据，下次启动重新生成 |

连接自己的 MCP 客户端用另外几个命令，步骤见 [MCP](MCP.md)：

| 命令 | 作用 |
| --- | --- |
| `./hearth-demo connect <名称> --provider <接收方> --purpose <用途>` | 登记一个客户端，此时它读不到任何内容。最多两个，示例 Agent 占一个 |
| `./hearth-demo client-config <名称> --client <种类>` | 打印客户端的配置，不含凭据 |
| `./hearth-demo disconnect <名称>` | 永久终止它的访问并删除凭据，腾出位置 |
| `./hearth-demo owner <命令>` | 所有者命令 `hearth-owner`，例如 `owner proposals` |

选项：`--home <目录>` 写在命令名**之前**，指定数据目录，用绝对路径。`start` 另有 `--port`、`--web-dir` 和 `--model-dir`，写在 `start` 之后。

**用了自己的 `--home`，之后的 `start`、`status`、`login-code`、`stop` 和 `reset` 都要带同一个。** 漏写时命令作用于默认实例：`stop` 会停止默认实例，它没有运行时说 “The demo is not running.”，而自己的那个仍在运行；`reset --yes` 则会删除默认实例的数据。启动选项不会保存，重新启动时 `--port`、`--web-dir` 和 `--model-dir` 也要重复。下文没有写 `--home` 的命令都指默认实例，自定义时照此补上。

默认端口是 8790，不用常见的 8787，它可能已被其他程序占用。

第一次启动约 15 秒，机器繁忙时更久。登录码只能用一次，10 分钟内有效。刷新页面不用重新登录，新标签页要用 `login-code` 另取一个。

### 确认能否聊天

**登录码只说明能登录，不说明能聊天。** 对同一个 `--home` 执行 `status`，再看页面左下角和 “Chat” 页。模型在 `status` 中的名称是 `inference`：

| 情形 | `status` | 左下角 | “Chat” 页 |
| --- | --- | --- | --- |
| 可以聊天 | 四项都是 `ok`，退出码 0 | “Everything works” | 输入框提示 “Ask Ember” |
| 没有模型，或模型目录不可进入 | `inference missing` 和原因，其余 `ok`，退出码 1 | “Model unavailable” | “There is no model file yet, so you can’t ask anything. You can still read earlier chats.”，输入框提示 “You can’t ask right now” |
| 模型已安装但没有运行 | `inference unavailable`，退出码 1 | “Model unavailable” | “The model on this computer isn’t available, so you can’t ask anything. You can still read earlier chats.” |
| 模型正在载入 | `inference loading`，退出码 1 | “Model is loading” | “The model is loading, so the first answer will take longer.” |

没有模型时，“My Data” 和分享仍可使用。七个步骤、生成期间撤销和核心挂起的演练都需要模型。

## 从自己的电脑打开

服务只在主机的 127.0.0.1 上，不开放公网端口。所有者用已有的 SSH 登录方式转发：

1. 登录主机，在仓库目录执行 `./hearth-demo start`，记下登录码。
2. 在**自己的电脑**上另开一个终端，执行下面的命令并让它一直开着。`<用户>` 和 `<主机>` 换成平时登录用的值：

   ```sh
   ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8790:127.0.0.1:8790 <用户>@<主机>
   ```

   端口已被占用时，这条命令会报错并退出。**转发没有成功就不要输入登录码**，此时该端口上的页面可能属于别的程序。

3. 在自己电脑的浏览器打开 `http://127.0.0.1:8790`，在 “Sign-in code” 中输入登录码，点 “Sign in”。
4. 看完后在页面的 “Settings” 中点 “Sign out”，在第 2 步的终端按 Ctrl-C，再在主机上执行 `./hearth-demo stop`。

`start --port`、`-L` 的两端和浏览器地址必须是**同一个端口**，否则网关按 Host 检查拒绝。若 8790 在任一端已被占用，选一个两端都空闲的端口，先停止自己的演示，再用 `start --port <端口>` 启动，另外三处同时改。登录码等同于所有者权限，不要转发给别人或写进文档。

## 在页面上走一遍七个步骤

按[路线](ROADMAP.md)的七步，使用预置的合成数据。界面是英文，下面引用页面上的原文。模型的措辞每次不同，**加粗**的结果必须成立。先[确认能聊天](#确认能否聊天)。要得到同样的起点，用一个新的 `--home`，或先 `reset --yes`（会永久删除该 `--home` 的演示数据）。

1. 登录后停在 “My Data”，能看到八条合成记忆。“Storage plan” 是示例 Agent `notes-agent` 写的，标为 “Said by an agent”。“Spare key” 是所有者自己的。
2. 打开 “Chat”，问 `What did the project decide about storage?`。**回答不含 “local storage”，也没有来源。**
3. 回到 “My Data”，打开 “Storage plan”，点 “Share”，再点 “Next: preview”。两项预览都写明内容、接收者、用途和到期时间，各点一次 “Approve”。
4. 回到 “Chat” 再问一次。等待时有进度和秒数，**回答整段出现，下方 “Based on 1 memory” 列出 “Storage plan”，Version 1**。它还没有经所有者确认，**回答最后一段是 “At least one source is unconfirmed.”**，由服务加上，模型自己也可能提到。
5. 点 “New chat”，问 `Where is the spare key?`。**回答不含 “blue box” 或 “bookcase”，也不透露有这条记忆。** 来源可能列出已分享的其他记忆，因为搜索按词匹配，但不会有 “Spare key”。此时末尾也会有未经确认的说明，它指的是列出的来源。
6. 在 “Storage plan” 页点 “Stop sharing” 并确认，回到第一个对话。**原来的回答变成 “This answer was withdrawn”**。在旧对话和新对话中再问，**都不含内容和来源**。
7. 执行 `./hearth-demo stop`，再执行 `./hearth-demo start`（重复原来的选项），用新登录码登录。**“Storage plan” 仍在，“Sharing” 中的授权仍为 “Stopped”，旧回答仍是收回状态**。“Activity” 中有批准、读取、停止分享和被拒绝的读取。

### 生成期间撤销

1. 重新分享 “Storage plan”。新建对话，问 `Search for the storage plan, then write a detailed introduction of about 200 words.`
2. 出现 “An answer based on memories appears all at once.” 时，点 “My Data”，对 “Storage plan” 点 “Stop sharing”。这一轮在后台继续。
3. 回到 “Chat”。**显示 “This answer was withdrawn”**。在浏览器开发者工具的网络面板中查看这次 `messages` 请求：**没有 `delta`、没有 `sources`，也没有标题和正文**，最后的 `done` 只有 `"withheld": true`。

等待期间点 “Stop”，这一轮应在几秒内结束，显示 “You stopped it here.”，不留下文字。

### 核心挂起时

冻结只针对自己启动的演示。先设 `DEMO` 为它的数据目录，再查出进程：

```sh
DEMO=<start 时 --home 的绝对路径>
pgrep -f -- "^[^ ]+ -IB $DEMO/site/app/bin/hearth-core serve"
ps -ww -o pid,stat,args -p <上面的 PID>
```

**发送信号前逐项核对**：第一条命令恰好输出一个 PID；第二条显示的程序路径与 `$DEMO/site/app/bin/hearth-core` 完全一致。`pgrep` 把路径当作正则表达式，可能匹配到相近的路径。没有输出、多于一个或路径不同，都不要继续。然后用核对过的 PID：

```sh
kill -STOP <PID>                            # 冻结，stat 变为 T
kill -CONT <PID>                            # 恢复
```

1. 分享 “Storage plan” 并得到一个回答。在 “Sharing” 中打开这项授权，然后冻结核心。
2. 立即点 “Stop sharing” 并确认。**显示 “Sharing may not have stopped”，不声称成功**。状态更新后（最迟 15 秒）写操作的按钮会停用，此时点不到，属正常。
3. 点 “Reload”，再点列表上方的 “Reload”。**约 3 秒后显示 “The data service isn’t responding” 和 “Try again”**，左下角为 “Data service isn’t responding”。
4. 打开 “Chat”。旧回答为 “This answer can’t be shown right now”，没有内容和来源。提问立即被拒绝，文字留在输入框。
5. 恢复核心，点 “Try again” 和 “Reload”。**同一页面恢复正常，不需要登录码**，旧回答重新出现，授权仍为 “Active”，因为第 2 步的请求没有发给挂起的核心。
6. 按上文“生成期间撤销”提长问题，出现 “Writing, then checking permissions” 后冻结核心。**约 15 秒内结束，没有正文**。核心正常时，写作超过半分钟也不会被中断，页面不提数据服务。
7. 冻结时执行 `./hearth-demo --home "$DEMO" stop`，约半分钟内结束，不留进程。

自动化版本是 `tests/test_core_hang.py` 和 `tests/test_core_hang_page.py`，用真实核心和测试专用的替身模型。

### 历史不会回来

撤销之后刷新页面、重新登录、重启，或重新分享同一条记忆，**旧回答都不会恢复**。只有重新提问才会得到新回答。

### 中文与英文

Ember 用提问的语言回答，记忆可以是另一种语言。预置数据以英文为主，“借书”和“备份频率”两条是中文。分享 “备份频率” 后，可以分别问 `How often are backups made?` 和“备份频率是多少？”。用中文问 “Storage plan” 也能找到。限制见[决策 025](DECISIONS.md)。

以上步骤的自动化版本是 `tests/test_demo_page.py`，使用真实页面、浏览器、网关、核心和模型。`tests/test_demo_real.py` 不经页面，另含两种语言的提问：

```sh
HEARTH_EMBER_MODEL_DIR=~/.local/share/hearth-ember/model .venv/bin/pytest tests/test_demo_page.py tests/test_demo_real.py
```

## 从另一份只读副本运行

验证者可以用自己的数据目录和端口，不影响他人的演示。程序目录可以只读，启动器不在其中写入：

```sh
git worktree add --detach <副本> <交付的提交>
cd <副本> && git log -1 --oneline          # 核对版本
export HEARTH_PYTHON=<已安装依赖的环境>/bin/python
DEMO=<尚不存在的数据目录>; PORT=<空闲端口>; MODEL=<模型目录>     # 都用绝对路径
./hearth-demo --home "$DEMO" start --port "$PORT" --model-dir "$MODEL"
./hearth-demo --home "$DEMO" status
./hearth-demo --home "$DEMO" login-code
./hearth-demo --home "$DEMO" stop
./hearth-demo --home "$DEMO" reset --yes      # 永久删除 $DEMO 中的演示数据
```

`HEARTH_PYTHON` 只提供依赖，程序总是来自副本本身。不设置时使用副本中的 `.venv`。数据目录须在仓库外，权限要求见[上文](#目录须能被隔离进程进入)。同一台机器上只宜运行一个模型，两个同时运行会慢数倍。

## 运行方式

一个监督进程管理四个服务，各用自己的 uid：核心、网页网关（所有者身份）、Ember 和推理服务。它们都不监听 127.0.0.1 以外的地址，只有网关使用 TCP。

- 数据在 `~/.local/share/hearth-demo`，可用 `--home` 更改。`logs/` 中每个服务一个日志，每次启动重写，不含记忆内容。
- 第一次启动写入少量标明 “Synthetic sample” 的记忆、一个示例 Agent 的说法和它的一项访问申请。Ember 开始时没有任何授权，须由你在页面上分享。写入没有完成就中断时，下次启动从头再来。
- **已有的演示数据从不改写、翻译或补充。** 旧版本生成的中文样本会原样保留。要得到新的英文样本，用一个新的 `--home` 目录，或对该目录执行 `reset --yes` 后再启动。`reset` 会**永久删除**该目录中的全部记忆、授权、对话和访问记录。
- 每次启动都安装仓库中当前的程序和 `web/`，数据不变。
- 核心或网关退出时，全部停止。Ember 或推理服务退出时其余继续，`status` 和页面会显示，不自动重启。
- 监督进程被强行杀死时，内核随即结束它的全部服务。
- 停止或重启后，所有网页会话失效，须用新登录码。

默认约需 5 GB 可用内存。首次提问在 CPU 上约需半分钟，之后多为 8 至 40 秒，视长度而定。
