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

启动器从不下载。没有模型时其余功能照常，它会给出这条命令，页面显示聊天不可用。装好模型后须停止并重新启动。

## 命令

| 命令 | 作用 |
| --- | --- |
| `./hearth-demo start` | 在后台启动全部服务，就绪后打印地址和登录码 |
| `./hearth-demo status` | 逐个询问各服务。全部正常时退出码为 0，部分不可用为 1，未运行为 3。`--json` 供程序读取 |
| `./hearth-demo login-code` | 签发新登录码（页面上的 “Sign-in code”），用于新标签页，不影响已登录的标签页 |
| `./hearth-demo stop` | 停止全部服务，确认没有遗留进程。数据保留 |
| `./hearth-demo reset --yes` | 删除演示数据，下次启动重新生成 |

选项：`--home <目录>` 写在命令名**之前**，指定数据目录，每个命令都要带。`start` 另有 `--port`、`--web-dir` 和 `--model-dir`。默认端口是 8790，不用常见的 8787，它可能已被其他程序占用。

第一次启动约 15 秒，机器繁忙时更久。登录码只能用一次，10 分钟内有效。刷新页面不用重新登录，新标签页要用 `login-code` 另取一个。

## 从自己的电脑打开

服务只在主机的 127.0.0.1 上，不开放公网端口。所有者用已有的 SSH 登录方式转发：

1. 登录主机，在仓库目录执行 `./hearth-demo start`，记下登录码。
2. 在**自己的电脑**上另开一个终端，执行下面的命令并让它一直开着。`<用户>` 和 `<主机>` 换成平时登录用的值：

   ```sh
   ssh -N -L 127.0.0.1:8790:127.0.0.1:8790 <用户>@<主机>
   ```

3. 在自己电脑的浏览器打开 `http://127.0.0.1:8790`，在 “Sign-in code” 中输入登录码，点 “Sign in”。
4. 看完后在页面的 “Settings” 中点 “Sign out”，在第 2 步的终端按 Ctrl-C，再在主机上执行 `./hearth-demo stop`。

两端的端口必须相同，否则网关按 Host 检查拒绝。若自己电脑的 8790 已被占用，用 `start --port <端口>` 换一个，转发命令中的两处同时改。登录码等同于所有者权限，不要转发给别人或写进文档。

## 在页面上走一遍七个步骤

按[路线](ROADMAP.md)的七步，使用预置的合成数据。界面是英文，下面引用页面上的原文。模型的措辞每次不同，**加粗**的结果必须成立。要得到同样的起点，用一个新的 `--home`，或先 `reset --yes`（会永久删除演示数据）。

1. 登录后停在 “My Data”，能看到八条合成记忆。“Storage plan” 是示例 Agent `notes-agent` 写的，标为 “Said by an agent”。“Spare key” 是所有者自己的。
2. 打开 “Chat”，问 `What did the project decide about storage?`。**回答不含 “local storage”，也没有来源。**
3. 回到 “My Data”，打开 “Storage plan”，点 “Share”，再点 “Next: preview”。两项预览都写明内容、接收者、用途和到期时间，各点一次 “Approve”。
4. 回到 “Chat” 再问一次。等待时有进度和秒数，**回答整段出现，下方 “Based on 1 memory” 列出 “Storage plan”，Version 1**。它还没有经所有者确认，回答应说明 unconfirmed。
5. 点 “New chat”，问 `Where is the spare key?`。**回答不含 “blue box” 或 “bookcase”，也不透露有这条记忆。** 来源可能列出已分享的其他记忆，因为搜索按词匹配，但不会有 “Spare key”。
6. 在 “Storage plan” 页点 “Stop sharing” 并确认，回到第一个对话。**原来的回答变成 “This answer was withdrawn”**。在旧对话和新对话中再问，**都不含内容和来源**。
7. 执行 `./hearth-demo stop`，再执行 `./hearth-demo start`，用新登录码登录。**“Storage plan” 仍在，“Sharing” 中的授权仍为 “Stopped”，旧回答仍是收回状态**。“Activity” 中有批准、读取、停止分享和被拒绝的读取。

### 生成期间撤销

1. 重新分享 “Storage plan”。新建对话，问 `Search for the storage plan, then write a detailed introduction of about 200 words.`
2. 出现 “An answer based on memories appears all at once.” 时，点 “My Data”，对 “Storage plan” 点 “Stop sharing”。这一轮在后台继续。
3. 回到 “Chat”。**显示 “This answer was withdrawn”**。在浏览器开发者工具的网络面板中查看这次 `messages` 请求：**没有 `delta`、没有 `sources`，也没有标题和正文**，最后的 `done` 只有 `"withheld": true`。

等待期间点 “Stop”，这一轮应在几秒内结束，显示 “You stopped it here.”，不留下文字。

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
./hearth-demo --home /tmp/hearth-demo start --port 8791
./hearth-demo --home /tmp/hearth-demo status
./hearth-demo --home /tmp/hearth-demo login-code
./hearth-demo --home /tmp/hearth-demo stop
./hearth-demo --home /tmp/hearth-demo reset --yes
```

`HEARTH_PYTHON` 只提供依赖，程序总是来自副本本身。不设置时使用副本中的 `.venv`。数据目录须在仓库外，且其上级目录允许其他用户进入，`/tmp` 下即可。同一台机器上只宜运行一个模型，两个同时运行会慢数倍。

## 运行方式

一个监督进程管理四个服务，各用自己的 uid：核心、网页网关（所有者身份）、Ember 和推理服务。它们都不监听 127.0.0.1 以外的地址，只有网关使用 TCP。

- 数据在 `~/.local/share/hearth-demo`，可用 `--home` 更改。`logs/` 中每个服务一个日志，每次启动重写，不含记忆内容。
- 第一次启动写入少量标明 “Synthetic sample” 的记忆、一个示例 Agent 的说法和它的一项访问申请。Ember 开始时没有任何授权，须由你在页面上分享。写入没有完成就中断时，下次启动从头再来。
- **已有的演示数据从不改写、翻译或补充。** 旧版本生成的中文样本会原样保留。要得到新的英文样本，用一个新的 `--home` 目录，或执行 `reset --yes` 后再启动。`reset` 会**永久删除**该目录中的全部记忆、授权、对话和访问记录。
- 每次启动都安装仓库中当前的程序和 `web/`，数据不变。
- 核心或网关退出时，全部停止。Ember 或推理服务退出时其余继续，`status` 和页面会显示，不自动重启。
- 监督进程被强行杀死时，内核随即结束它的全部服务。
- 停止或重启后，所有网页会话失效，须用新登录码。

默认约需 5 GB 可用内存。首次提问在 CPU 上约需半分钟，之后多为 8 至 40 秒，视长度而定。
