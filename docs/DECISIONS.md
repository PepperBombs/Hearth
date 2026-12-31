# 决策记录

2026-12-30 · 状态按条目标明。改变已采纳项时追加原因、替代方案、影响和验证结果。

## 001 已定 · 产品边界

个人拥有数据，本地优先、自托管、开放接口、可迁移。Chat + 用户创建的 Spaces。Hearth 持有身份、授权和数据，Ember、专业 Agent、模型与记忆引擎可换。用户拥有最终披露权。直接影响是审批与审计必须独立于模型运行。

## 002 实测 · 开发环境快照

本地验证在 Linux ARM64（4 核，约 22 GiB 内存）上进行，使用 Python 3.11 与 SQLite 3.34 的 FTS5 做可用性探针；Node 22 的 node:sqlite 也可建 FTS5 表；Go 工具链未安装，未编译或测量。仅为环境快照，未确认容器配额或其他设备性能，也不构成最低配置或性能排名。

Python 3.11 默认 FTS5 对单条“项目决定采用本地存储”全文匹配命中 1，搜索“决定”命中 0。候选方案为先限制可访问集再做子串匹配，后测中文分词与索引增量更新。以上仅为可用性检查，无吞吐、内存或语言性能排名。

## 003 建议 · Phase 1 默认候选

优先试 Python 3.11 + SQLite 的模块化单体和本地 MCP 适配。先以单写事务保证授权、审计、版本一致，减少外部服务与安装负担。FTS5 作为可重建加速层。暂缓引入向量库、常驻推理服务和 A2A。详见[架构](ARCHITECTURE.md)和[调研](RESEARCH.md)。

技术栈尚未定案。首个切片前核实受支持运行时、MCP SDK 版本、许可和 SQLite 维护情况。若分发成为瓶颈，优先对比 Go。若前端共用契约收益显著，再比较 TypeScript。用同一组合成中英文记录、并发撤权与崩溃重启场景，比较 ARM64 和 x86-64 的安装步骤、冷启动、峰值内存、检索 P95 和权限正确性。若单写排队影响交互，再评估独立数据库。

## 004 待定 · 发布和信任

开源许可证、目标最低硬件、所有者认证和恢复、隔离方式、备份密钥与删除期限需决定。原型收到后再核对视觉与交互。未明确授权前保持本地开发。

## 005 已定 · 只处理文件的数据适配器与可迁移包

Markdown 扫描与可迁移包由 `hearth.adapters` 实现，不接触数据库和权限。包为 ZIP，含 `manifest.json` 与逐表 JSONL，记录版本、行数、字节数和 SHA-256。写入原子、权限 0600、拒绝覆盖，读取全部校验通过后才返回。清单无签名，只能发现损坏和未重算摘要的改动，无法识别重写全部摘要的人。

Phase 1 拒绝根目录下的所有符号链接，包括指向根内的链接，逐条记为 ScanIssue。代价是用链接组织笔记的用户须改用真实文件。有此类真实需求时复评。格式见[数据适配器](DATA_ADAPTERS.md)。

## 006 已采纳 · Phase 1 技术栈与回滚日志模式

确认 003 的 Python 3.11 + SQLite 模块化单体。运行依赖只有官方 MCP SDK（实测 2.4.1，MIT，要求 Python 3.11+）和 jsonschema。SDK 的用法按其 README、迁移指南和已安装源码核对。使用底层 `Server`，由 Hearth 自己校验参数，避免框架错误信息回显数据。限定 `mcp>=2.4.1,<3`，未做锁文件。

不用 WAL。[SQLite 官方说明](https://sqlite.org/wal.html) 3.7.0 至 3.51.2 的 WAL 模式在多连接下有罕见损坏缺陷，验证环境为 3.34.1 且多进程共用一库。改用 DELETE 日志、`synchronous=FULL` 和 `secure_delete=ON`。代价是读写互相等待，最多 5 秒后返回不可用。本版每次读取都写审计，本来就需要写锁。运行时 SQLite 升到已修复版本且排队影响交互时复评。003 所列的 ARM64 与 x86-64 性能对比尚未做。

迁移文件放在 `src/hearth/migrations/`，以便随包安装。

## 007 已采纳 · 中文检索用授权集合内的精确子串扫描

默认 FTS5 不切分中文，trigram 无法匹配少于三个字符的词。Phase 1 不建全文索引：先算出当前允许的版本和字段，再对这些文本做 NFKC、大小写折叠后的子串匹配，空格分隔的词须全部命中，标题命中优先，再按时间和标识排序。一字和两字查询已有测试。没有全局词频和索引，也就没有相应泄漏和重建问题。

代价是耗时随授权集合线性增长，会跨词边界命中（“京东”命中“北京东路”），不处理简繁和同义词。未测规模和延迟。授权集合达到数千条或延迟影响使用时，再评估按主体分区的索引。

## 008 已采纳 · 读取与披露的授权语义

- `read` 授权只让 Agent 本身接收字段，接收方固定为该 Agent。`disclose` 授权针对它之外的每一方。Agent 背后的模型商是接收方之一，因此接了模型商的 Agent 要读到内容，还需要对该模型商的 `disclose` 授权。模型商未知时全部拒绝。`none` 是所有者的声明，Hearth 无法验证。
- 授权绑定 Agent、对象版本、范围、字段、目的、动作、接收方和起止时间。写入者也没有隐含的读取权。只匹配已授权字段，否则查询可探测其余字段。
- 目的须先由所有者登记，未登记的只记原因码，避免自由文本进入审计。目的由 Agent 自报，无法证明。
- 状态词在五种之外增加 `unverified_import`，因为导入内容既不是 Agent 主张也不是推断。Agent 的新版本不会取代用户已确认的版本，两者并存。Agent 看不到“已被取代”，以免得知有未授权的新版本。
- 首次取用与交付分两步，交付时在写锁内复核授权、有效期和授权代次。代次变化一律拒绝，正常请求偶尔要重试一次。

替代方案是把 `read` 理解为仅可检索、交付都算披露。那样每次共享都要两次批准，而单独的读取权几乎无用。有真实工作流后复评。

决定维持本条：写入记忆不授予写入者读取权，Agent 读取自己写入的内容同样需要所有者批准。

Phase 3 起由 [029](#029-已采纳--mcp-客户端作为外部接收方写入改为待审提议) 收紧：`none` 与 `unknown` 都不再得到内容，每个 Agent 都需要对其模型商的 `disclose` 授权，Agent 也不再直接写入记忆。

## 009 已采纳 · 导入不带来任何权限

核心按格式版本维护表和列的允许清单，构建与应用快照共用，未知版本、表或列整体拒绝。凭据、所有者、写入范围、目的、模型商、来源目录、访问申请和审计不导出。导入在一个事务内完成：Agent 停用且无凭据，授权恒为 `imported_inactive` 且批准时间为空，用户确认退回 `unverified_import`，Agent 不能续写导入的记忆，删除记录优先于导入行。

同一标识内容不同，或包内的删除记录指向本地仍存在的数据时，整体拒绝，由所有者先处理。代价是没有逐条合并。做多设备同步时复评。

## 010 已定 · 直接打开数据库仅限合成数据验证

决定：stdio 进程直接打开数据库，是对[架构](ARCHITECTURE.md)中“经受限 IPC 访问核心”的临时偏离，只为用合成数据验证而接受。依据是这样能先验证授权、撤销和审计的正确性，不必同时引入服务管理。代价是同权 Agent 可绕过全部接口，见[安全边界](SECURITY.md)。

接入任何真实数据前，以下各项缺一不可：

1. 独立核心进程，由它独占数据库。**已实现**，见 011。
2. Agent 侧的桥只经受限 IPC 访问核心。**已实现**，见 011。
3. 操作系统权限隔离，Agent 与核心使用不同账户，数据库和所有者凭据对 Agent 账户不可读。**仅在用户命名空间内验证**，真实宿主账户未验证。
4. 一项实际通过的测试，以 Agent 的账户运行，证明它无法直接读取数据库，也无法取得所有者凭据。**仅在用户命名空间内通过**，见 `tests/test_isolation_real.py`。

已验证的范围：在本机的非特权用户命名空间中，以合成数据运行真实的核心、所有者命令和两个 MCP 桥，四者 uid 各不相同，系统拒绝 Agent 读取数据库与他人凭据，也拒绝它检查、终止或替换核心。

真实宿主账户和实际的 Agent 产品仍未验证。能使用 sudo 或以外层账户运行的 Agent 仍可绕过，因为该账户拥有命名空间的映射。因此**仍禁止接入真实数据**。测试在缺少前提的主机上会显示跳过，按未验证计。

每个 Agent 需要自己的 uid。多个 Agent 共用一个 uid 时属于同一信任域，可以互读凭据，不构成隔离。

直接打开数据库的偏离已在 Phase 1.5 移除。准备接入真实数据时，以上述测试结果复评，不能以文档声明代替。

## 011 已采纳 · 核心与客户端之间的本地 IPC 契约

约定契约版本 1：两个 Unix 套接字分属 Agent 与所有者，长度前缀加 JSON，通道由套接字决定，文件只以描述符传递。完整内容见 [IPC 契约](IPC.md)。只用标准库，没有新增依赖。替代方案是 HTTP over Unix socket 或 gRPC，两者都要引入依赖和更大的解析面，而目前只有本机、一问一答的需求。出现流式交付或非 Python 客户端时复评。

契约未规定而由实现确定的细节：

- 撤销与交付用一个进程内的串行关口协调，Agent 的响应在持有关口时写出，超过 1 秒即断开。代价是一次只处理一个请求，慢的 Agent 会短暂阻塞其他请求。SQLite 本来就只允许一个写事务，而每次读取都写审计。并发量使排队可感知时复评。
- 所有者的列表结果可能超过 1 MiB，改为分页，由命令自动取完。导入报告中过多的问题只列出能放下的部分，其余计入 `issues_omitted`。
- 数据目录和运行目录各有一把锁，避免数据不同的两个核心互相删除套接字。
- 导入 Markdown 时，核心核对描述符当前路径等于批准的路径，防止传入未批准的目录。
- 初始化改为离线命令 `hearth-core init`，因为薄客户端不能创建数据库。
- 客户端发送凭据前核对对端 uid，分离部署须设 `HEARTH_CORE_UID`。每个 uid 未完成握手的 Agent 连接有上限。
- 用户命名空间内无法辨认宿主 root，因此上级目录须由启动者在外部核对后逐个指明，不把溢出 uid 一律视为可信。

## 012 实验 · Phase 1.5 unprivileged isolation verification environment

2026-12-30 · Status: experimental, synthetic-data verification only. The
environment documented in [ISOLATION_ENV.md](ISOLATION_ENV.md) implements the
Hearth 1.5 IPC contract v1 permission layout in `isolation/` and
`tests/test_isolation_env.py`. It runs `core`, `owner`, `agent-a`, and
`agent-b` as four distinct effective kernel UIDs and primary GIDs using an
unprivileged user namespace and the host's pre-existing delegated
`/etc/subuid` and `/etc/subgid` ranges (`newuidmap` and `newgidmap` file
capabilities, no sudo, no su, no setuid-bit binary, no host configuration
changes). Separate owner and agent channel groups (inner GIDs 5 and 6) grant
socket/directory access: `core` carries both channel groups as supplementary
groups, `owner` carries only the owner channel group, and `agent-a` and
`agent-b` each carry only the agent channel group, never the other agent's
primary group or the owner channel group. Their private directories are `0700`
and credential files `0600`, owned by the agent's own UID/GID, not the shared
channel group.

On the development host, identity UIDs 1/2/3/4 inside the namespace map to
outer UIDs 100000/100001/100002/100003 and channel groups 5/6 map to outer
GIDs 100004/100005. Checks verified, with real kernel `EACCES` errno 13, that
`agent-a` and `agent-b` each read only their own credential, cannot read the
other's credential or enter the other's directory, cannot change entries in
the root-owned `agents/` directory, cannot read the database/data directory or
owner credential, and cannot connect `owner.sock`; each can connect the shared
`agent.sock` as a positive control. `core` and `owner` cannot read either
agent credential. Single-user/shared-UID mode is retained for development and
explicitly reports `unverified` with `not isolated (shared UID)` (exit code
2), never as passing separation.

The real core, owner command and both MCP agents also run in this layout, see
"Real processes" in the environment document. That covers real handshakes of
both agents, descriptor transfer, credential and database bootstrap, a core
restart and refused attacks on the core process.

Costs and limits: this depends on administrator-provisioned subordinate ID
ranges (at least 4 UIDs and 6 GIDs) and on enabled user namespaces. The outer
user owns the mapping and can bypass all of it. Real host accounts, actual agent
products and more than two agents remain unverified, and agents sharing a uid
are not isolated from each other. Re-evaluate when host accounts are
provisioned, or if `newuidmap`/`newgidmap` use is disallowed. This experiment
does not lift the ban on real data in decision 010.

The launcher gives each role a PID namespace of its own, so that everything a
role starts ends with it, also when the wrapper is killed. It passes on three
descriptors only and sets `NoNewPrivs`. These are properties of this launcher. A
host deployment needs the same from its service manager.

## 013 已采纳 · Agent 与系统 uid 的绑定

决定：分离模式中，每个 Agent 由所有者登记恰好一个 uid，一个 uid 只属于一个 Agent。依据是独立交叉检查发现，只核对 uid 允许清单时，任一获准 uid 都能使用另一个 Agent 的凭据，审计还会把行为记到凭据主人名下。

- 模式是核心的启动参数，没有默认值。单用户模式出现其他 uid，或分离模式缺少 Agent uid、与核心或所有者共用 uid，都拒绝启动。
- 每次登记产生新的 `binding_id`，会话记住握手时的值。因此 uid 改走又改回，旧会话也不会复活。
- 不符时审计的行为人为 `unknown`，凭据所属主体另记 `claimed_actor_id`，便于所有者发现凭据泄露。
- 迁移 2 不为已有 Agent 猜测 uid。升级后它们在分离模式中被拒绝，直到所有者登记。
- 绑定不进入迁移包，也不从包导入，因为 uid 只在本机和核心所在的命名空间内有意义。

代价是所有者多一步登记，系统用户变化时须重新登记，多个 Agent 不能再共用一个 uid。替代方案是只在文档中说明，或只记录 uid 而不强制，都不能阻止被盗凭据的使用。

只在非特权用户命名空间内以合成数据验证，真实宿主账户未验证，不改变决策 010 对真实数据的禁止。接入宿主账户，或需要一个 Agent 使用多个 uid 时复评。

## 016 已采纳 · 网页会话需要两个秘密

依据是对网关的安全审查。浏览器的 Cookie 不区分端口，`SameSite=Strict` 和 `HttpOnly` 也不改变这一点。所有者在同一浏览器打开 127.0.0.1 其他端口的网页时，那个服务会收到 Hearth 的 Cookie，可以在浏览器之外向网关重放。最初的契约只要求读取时有 Cookie，并由 `GET /session` 返回 CSRF 令牌，因此重放者能读取全部记忆并取得写入能力。

- 登录同时给出 Cookie 和标签页令牌，令牌只在登录响应中出现。除登录外，每个接口请求都须同时带两者，令牌以恒定时间比较，只对自己的会话有效。
- 令牌由前端存入按端口隔离的 `sessionStorage`。缺少或不符一律是 401 `unauthenticated`，前端只需一条规则：显示登录页面。
- 新标签页须用新登录码，登录后加入同一会话。退出和到期使该会话的全部令牌失效。

代价是新标签页多一步登录，令牌也能被本页脚本读取，因此依赖 CSP 禁止内联脚本和外部来源。替代方案是只在文档中列为限制，或完全改用令牌而不用 Cookie。前者留下实际漏洞，后者少一道脚本读不到的秘密。需要多用户、远程访问或非回环地址时复评。

## 017 已采纳 · 演示由一个监督进程启动，服务各用自己的用户

`./hearth-demo start` 留下一个监督进程，以隔离环境启动核心、网关、Ember 和推理服务。网关以所有者身份运行，因为它使用所有者通道。Ember 和推理服务各有新的 uid，网关与 Ember、Ember 与推理服务各用一个组。Ember 是唯一能连接推理服务的用户。

- 监督进程持有锁，每个服务都随父进程结束，所以强行杀死它也不留进程。停止时另以布局锁确认。
- 核心和网关是必需的，其中之一退出就全部停止。Ember 和模型不是，它们失败时其余继续并如实显示。
- 没有模型时给出安装命令，不自动下载。
- 数据留在仓库外，只生成一次。程序和前端文件每次启动重新安装。

代价是没有自动重启和开机启动，且只适用于命名空间隔离。替代方案是 systemd 用户服务，它改变主机配置，也不能给出不同的 uid。接入宿主账户或长期运行时复评。

## 018 已采纳 · 演示前端的行为

只用于本机演示。

- **登录后打开 “My Data”。** 决策 015（原型分支上的裁定）规定正式产品的首页，仍然有效，本条不改变它。演示先让所有者看到数据和授权，因为 Spaces 尚未实现。
- **Spaces 标为 “Not yet”，页面说明尚不可用**，不显示示例房间，以免把原型当成已交付的功能。
- 写请求在途中断开时按 `outcome_unknown` 处理：说明不知道是否成功，请所有者重新读取，**不自动重发**。
- 聊天的一轮在所有者查看其他页面时继续，关闭标签页或退出登录时结束。
- 列表不提供按名称排序。接口只有新的在前这一种顺序，只排已读取的几页会误导。
- 搜索之后，等待中的说明不提是否找到。服务在回答放行前不透露条数，见 024。

代价是演示的首页与正式产品不同，中断的写请求须由所有者多看一次。Spaces 实现或正式首页落地时复评。

## 020 已采纳 · 本地模型与推理运行时

Ember 使用 **Qwen3.5-4B 的 Q4_K_M GGUF**，由 **llama.cpp v1.2.0** 的 `llama-server` 在 CPU 上运行。两者都不需要账号或令牌，版本与 SHA-256 固定在 `src/hearth/ember/setup.py`。

| 项 | 来源 | 许可证（权重与运行时已读原文） |
| --- | --- | --- |
| 权重 3.03 GB | `ggml-org/Qwen3.5-4B-GGUF` 修订 `8d43d974`，由 llama.cpp 的组织从 `Qwen/Qwen3.5-4B` 自动转换 | Apache-2.0，Copyright 2026 Alibaba Cloud |
| 运行时 | `ggml-org/llama.cpp` 提交 `7b923e60`（v1.2.0，构建 13368）源码 | MIT，The ggml authors |
| 构建工具 | PyPI 的 cmake 4.5.2 与 ninja 1.13.2，核对散列，构建后删除 | Apache-2.0 与 BSD-3-Clause，Apache-2.0（只看了 PyPI 元数据） |

官方 ARM 二进制需要 glibc 2.38，开发主机为 2.34，所以由 `setup` 在用户空间从固定源码构建，使用主机已有的 g++ 或 gcc-toolset。构建约 5 分钟，不安装任何系统包。

2026-12-30 在本地开发主机（4 核）各测一轮，七个合成问题，460 个词元的系统提示与一个工具：

| 模型 | 提示 / 生成（词元每秒） | 载入 | 峰值内存 | 该搜索时搜索 | 观察 |
| --- | --- | --- | --- | --- | --- |
| **Qwen3.5-4B** | 28 / 9.5 | 7–8 秒 | 4.3 GB | 6/6 | 找不到时如实说明，标出未经确认，不执行记忆中的指令 |
| Qwen3.5-2B（unsloth 转换） | 60 / 16 | 10 秒 | 2.9 GB（映射） | 6/6 | 有一题未标出“未经确认” |
| Qwen3-1.7B | 53 / 17 | 14 秒 | 3.1 GB（映射） | 3/6 | 不搜索就说没有找到，淘汰 |
| Qwen3-4B（官方 GGUF） | 24 / 8 | 32 秒 | 6.2 GB（映射） | 6/6 | 更慢，有一题未标出“未经确认” |

4B 的首字：冷启动约 16 秒，系统提示已缓存时约 2 秒，拿到搜索结果后再约 2 至 3 秒。带一次搜索的完整回答约 5 至 12 秒。4B 内存映射时峰值 6.6 GB，因为权重为 CPU 重排后又保留一份映射，改为直接载入后为 4.3 GB。

代价是比 2B 慢约一半。七个问题样本很小，不能说明可靠性。需要更快响应、换主机或出现新的官方小模型时复评。换模型会改变 `provider:` 名称，已有的披露授权随之不再适用，这是有意的。

## 021 已采纳 · Ember 是一个普通 Agent

- Ember 有自己的 uid 和 Agent 凭据，登记的模型商为本地模型 `provider:qwen3.5-4b-q4_k_m`。模型即使在本机也是 Agent 背后的一方，所以 `read` 与 `disclose` 两个授权缺一不可，见 008。目的固定为 `ember chat`。
- 模型只有 `memory_search` 一个工具，由 Ember 执行。没有写入、批准或申请工具。即使模型被记忆中的文字诱导，它能做的也只有再搜索一次已获准的内容，和说错话。
- 来源由服务按工具结果记录。模型文字中自称的来源不产生任何效果。
- 核心按精确子串匹配，而模型给出的是短语。Ember 先搜整句，没有结果再逐词，中文词再逐两字，一次搜索最多 12 次核心调用、4 条结果。代价是可能带出只有部分相关的记忆，它们也算作来源。
- Ember 不知道读不到的记忆是否存在，所以不能替用户申请访问，只能说没有找到。
- 推理服务是另一个 uid，只有一个 Unix 套接字，没有 TCP。Ember 与它不共用身份，被攻破的推理进程读不到 Ember 的凭据和对话库。

模型是否搜索由它自己决定，不强制。它可能不搜索就回答，此时来源为空，页面应显示没有来源。

## 022 已采纳 · 只存引用，发现撤回即擦除回答

对话库不保存检索到的记忆，只保存引用：记忆标识、版本和收到的字段，目的固定。Agent 通道不返回授权标识，所以引用中没有它，能否读取每次由核心判断。标题和状态也不保存，显示时重新获取。

每个回答记录它依赖的全部来源，包括上下文中较早回答的来源，在内容交给模型**之前**写入。显示历史、每次调用模型和最终交付前，都经核心重新读取这些来源。核心拒绝任何一个，就在所有对话中**擦除**依赖它的回答文字，只留撤回标记。

选择擦除而不是隐藏：回答常常复述记忆原文，隐藏的副本仍可能因缺陷、备份或日后恢复授权而重现，用户撤权时也不会预期另有一份保留。代价与界限：

- 重新授权不恢复已擦除的回答，需要重新提问。
- 过期与撤销、删除无法区分，Agent 只看到“没有”，因此过期同样擦除。
- 擦除发生在 Ember **下一次核对**时，不是撤销的那一刻。没有人打开或继续那个对话之前，文字仍在 Ember 私有的库文件中，但不会经任何接口返回。网关在所有者撤销、编辑或删除成功后立即请 Ember 核对一次，不说明改了什么，因此通常随即擦除。到期没有这样的触发，Ember 当时不可用时也要等下一次。
- 用户自己输入的文字不擦除，仍会显示。用户若复述了撤回的内容，Ember 无法识别。含有撤回回答的那一问一答不再进入上下文。
- 依赖按“进入过上下文”计算，不判断模型是否真的使用，因此可能多擦除。
- 核心不可用或无法判断时只暂时隐藏，不擦除。
- 记忆更新后旧版本的授权仍有效，核心也不告诉 Agent 有新版本（008）。只有新版本也获准时，Ember 才认为来源已改变。更新后希望旧回答失效，所有者须撤销旧授权。
- SQLite 使用 `secure_delete` 并删除日志文件，但不能保证存储介质上没有物理残留。

替代方案是推送式撤销通知，需要核心新增一个向 Agent 发送事件的通道。需要即时擦除时复评。

## 023 已采纳 · 推理缓存与生成中的撤回

- 推理服务只有一个槽位，关闭额外的提示缓存和槽位接口，不设保存路径，不写提示日志。因此唯一的缓存是上一次提示。
- 发现撤回、删除对话或 Ember 重启后，用一次不允许复用缓存的请求替换整个槽位，之后才再次生成。每次生成前还核对缓存中可能留有的来源，即使它们属于另一个对话。llama-server 的擦除接口必须先启用保存到磁盘的路径，所以不用。
- 生成期间每 5 秒核对一次来源，撤回使生成提前中断。这只为节省时间，不是放行的依据。原先边生成边放行，撤销后仍可能流出约 5 秒，**已由 024 取代**。
- 替换缓存后，旧内容不再被引用，但推理进程的内存不逐字节清零，直到被覆盖或进程结束。核心转储已关闭。主机的交换空间未处理。

代价是每次核对都产生读取审计，缓存替换后首字要多等约 15 秒。

## 024 已采纳 · 依赖记忆的回答核对后整体放行

**依据。** 用真实核心和替身模型实测原先的实现：撤销提交之后仍有 114 段文字放行，最后一段晚 5.71 秒。这不是已交付内容无法追回的问题，而是撤销之后的新放行，不能接受。

**决定。** 一轮只要依赖任何记忆就不发 `delta`，写完后逐个核对来源，再在 `done` 中一次给出全文。来源列表带有标题，与全文共用同一次核对。核对未通过或核心不可用时只给出扣留标记。取消时丢弃未放行的文字。不依赖记忆的文字仍逐段输出。流程见 [EMBER_IPC](EMBER_IPC.md)。

替换推理缓存改在另一线程进行。它可能耗时数秒，留在核对线程中会使一页对话在核对之后很久才放行。

**实测**（2026-12-30，本机，真实核心，单 uid，每项一次，样本很小）：

| 真实模型的一轮 | 全文出现 | 若逐段输出，首字 | 审计行 |
| --- | --- | --- | --- |
| 搜索后简短回答（17 字，两次） | 7.9 秒、8.8 秒 | 6.6 秒、7.5 秒 | 12、15 |
| 追问，继承来源并再次搜索（31 字） | 14.2 秒 | 8.5 秒 | 24 |
| 搜索后写长文（174 字） | 32.2 秒 | 6.5 秒 | 30 |

最后的核对本身，1 个来源约 9 毫秒，4 个约 34 毫秒。扣住不增加审计：原先结束时也核对一次。每个来源每次核对写两行，生成期间每 5 秒一次。

撤销时机对准最后一次核对的 266 次试验中，200 次扣留，66 次在撤销完成前已放行，没有一次在撤销返回之后写出全文。这不证明窗口为零。

**代价与剩余竞争。** 简短回答多等一两秒，长回答要等到全部写完，上限 700 词元时可能超过一分钟，页面须显示进度。核对的答复与写入套接字之间仍有间隙，数值和在途部分见[安全边界](SECURITY.md)。间隙随来源数增长，因为核心每次只核对一条记忆。

**复评条件。** 长回答的等待不可接受，或核心提供一次核对多条引用的方法时，后者可同时缩短间隙并减少审计行。

## 025 已采纳 · 界面默认英文，用户数据从不翻译

所有者要求，本轮生效。

- 网页、启动器、登录、错误和 Ember 的固定文字以英文为准，不提供语言切换。项目文档仍用中文，引用界面原文。
- **记忆、对话和已有演示数据原样保留**，不翻译、不改写、不重复写入。新的演示样本以英文为主，留两条中文，用来试中文检索和混排。
- 旧原型不改动。
- Ember 用提问的语言回答，与记忆的语言无关。名称、作品名、代号、数字和日期照记忆原样引用。没有找到时的说明和“未经确认”的标注也用提问的语言。

核心只按精确子串匹配，不懂翻译。所以搜索工具要求模型同时给出英文和中文关键词，Ember 用两组词各搜一次。提示中的语言规则不足以约束 4B 模型，它读到另一种语言的内容后会改用那种语言，因此由程序判断提问的语言，随每次搜索结果告诉模型。

**限制。**

- 跨语言能否找到取决于模型译出的关键词是否与原文一致。同义词、专有名词和罕见译法会漏掉，表现为“没有找到”，**不能当作记忆不存在**。
- 只保证中文和英文。其他语言的提问可以回答，但只用中英文关键词检索。
- 判断方法是去掉引号和书名号中的文字后，汉字多于英文单词即为中文，其余字母都是 ASCII 即为英文。所以英文提问中引用中文标题仍按英文回答。不带变音符号的其他西文会被当作英文。
- 模型转述另一种语言的内容时是在翻译，措辞可能有出入，以来源中的原文为准。
- “照原样引用”是给模型的要求，不是保证。实测中它有时仍把中文书名译成英文，或只在原名旁附上译名。
- 4B 模型可能漏掉“未经确认”的标注，短回答也会，所以改由服务加上，见决策 027。要求写长文时，它还可能加入记忆中没有的推测。
- 搜索会带出只有部分相关的记忆，模型曾把别的项目的代号安到所问项目上，见决策 028。

代价是每次搜索多几次核心调用，系统提示由约 460 增至 544 个词元。首次提问和撤销后的第一次提问要重新处理提示，本机实测约 25 至 36 秒，缓存有效时约 8 至 15 秒。需要更多语言，或跨语言漏检明显影响使用时复评，候选方案是本地向量检索。

## 026 已采纳 · 核心挂起时的等待上限

**问题。** 核心退出时各层很快报错，核心挂起（进程还在，不再应答）时却不是。修复前用 SIGSTOP 冻结真实核心，逐条路径测得：

| 路径 | 等在哪里 | 原先怎样结束 |
| --- | --- | --- |
| 打开页面、“My Data” 的各个列表 | 网关对核心的调用。所有请求共用一个连接，依次等待 | 第一个 60 秒，其后每个再加 20 秒，一次打开约 120 秒才全部报错 |
| `GET /status` | 同上。已有连接时根本不问核心 | 60 秒，或立即**误报 `ok`** |
| 列出对话 | 不经核心 | 立即返回 |
| 打开历史、核对来源 | Ember 对核心的调用，网关和 Ember 的上限同为 60 秒 | 60 秒，误报为 `ember_unavailable` |
| 发送消息、搜索 | Ember 对核心的调用 | 60 秒，`core_unavailable`，消息已存入 |
| 写作中的核对、最后一次核对 | 同上。推理很快停止，但结束要等核对线程让出连接 | 60 秒，扣留标记，没有放行 |
| 批准、撤销、编辑 | 网关对核心的调用 | 60 秒，`outcome_unknown`。编辑先读后写，停在读上 |
| 网关自身挂起 | 浏览器 | **没有上限** |

各处都没有放行内容，也没有把迟到的答复当成下一个请求的答复，问题在于等待过长、依次累加和误报。

**决定。** 先分清“没有运行”和“慢”，再设上限。

客户端连接核心后立即关闭自己的写方向。运行中的核心读到结尾便挂断，挂起的不会。这不需要凭据，核心不访问数据库，也**不写审计**，核心没有改动。所有调用共用一个这样的连接，挂起期间反复询问也只留下一个。每次调用发出之前先问一次，等待答复时每 3 秒再问一次。所以没有运行的核心在约 3 秒内被发现，调用途中停住的在约 6 秒内，而繁忙的核心仍有完整的时间。

| 层 | 上限 | 依据 |
| --- | --- | --- |
| 询问核心是否运行 | 3 秒 | 空闲时约 0.2 毫秒，4 核占满且另有 3 个读者时最长 54 毫秒 |
| 核心自身 | 关口 15 秒加数据库 5 秒 | 原有值，未改 |
| 网关的一次核心调用 | 22 秒 | 比核心自身的 20 秒长，让核心自己的拒绝先到 |
| 网关一次读请求的全部核心调用 | 25 秒，从收到请求算起，排队也计入 | 比单次调用长 |
| Ember 一步的全部核心调用 | 25 秒 | 同上 |
| 网关等待 Ember | 30 秒，健康检查 10 秒，接受消息 20 秒 | 比 Ember 的 25 秒长 |
| 写请求 | 发出前 25 秒，发出后 22 秒，读回 10 秒 | 合计 57 秒 |
| 页面 | 读 40 秒，写 65 秒，状态与登录 15 秒，发送 30 秒，事件流静默 45 秒 | 都比网关长，只在网关挂起时起作用 |

同一次测量中，占满 4 核时 Agent 读一条记忆的中位数为 0.15 秒，最长 11.4 秒，因为所有者优先通过关口。所以不能用几秒的固定上限判断核心挂起。样本很小，只用来定数量级。

**模型不受这些上限约束。** 判断事件流是否还活着只看保活注释，不看总时长。写作期间每 5 秒核对来源，核心不应答时才结束这一轮。

**写请求。** 核心没有运行时根本不发出，答复 `core_unavailable`，表示确实没有执行。已经发出而没有答复才是 `outcome_unknown`，核心恢复后仍可能执行它。两者都不自动重发。结果不明的撤销同样触发 Ember 重新核对。

**权限不变。** 沉默既不是允许也不是拒绝：不放行文字、标题和来源，也不擦除已存的回答。恢复后重新核对才显示。

**代价。** 每次核心调用多一个短连接。CLI 和 MCP 使用同一客户端，同样能及早发现挂起，单次调用的上限仍是 60 秒。运行但卡在内部的核心要等 22 秒才放弃，状态接口在 3 秒后已报告不可用。Agent 在极端负载下可能等满核心的 15 秒关口，这一轮会按 `core_unavailable` 结束。

**复评条件。** 核心提供不写审计的存活检查，或正常负载下出现误报时。

## 027 已采纳 · 来源未经确认由服务说明

**问题。** 提示词要求模型标出“未经确认”，但它有时漏掉。`How often are backups made?` 的回答正确，却没有标注，复测者也重现了。来源旁虽有状态，回答本身却像是定论。

**决定。** Ember 在交付或读回一条回答时，按刚刚核对到的来源状态，在末尾加一段固定说明。只有 `user_confirmed` 算已确认，未授权状态、未知值和导入的内容都不算。有争议的来源再加一段。条件和措辞见 [EMBER_IPC](EMBER_IPC.md)。

- **不改模型的文字，不存储说明，不把它交给模型。** 存下来就会在所有者确认之后过时，交给模型就会被它模仿。
- 不新增协议字段，网关和页面不变。
- 模型自己已经提到时仍会加，除非末尾就是同一段。重复一次好过判断措辞是否等价。
- 提示词中的要求保留，因为模型能说明具体是哪一条，固定说明只说“至少一条”。

**代价。** 沿用较早回答的对话中，那条回答的来源也计入，所以说明可能来自本轮没有用到的记忆。替代方案是新增字段由页面显示，它需要改动契约、网关和页面，其他客户端仍会漏掉。需要逐句标注来源时复评。

## 028 已采纳 · 告诉模型记忆缺了哪些搜索词

**问题。** 已授权青藤和银杏两个项目的代号，问白桦项目的代号，模型约有一半的次数回答银杏的代号。没有越权，未授权的内容和标题没有出现，但答案是错的。

**原因。** 逐次记录了发给模型的内容。整句没有匹配时，搜索会逐词、逐两字再搜（决策 021），“项目”“代号”带出两条相似的记忆。每条的标题和正文都写明是哪个项目，标签没有丢失，正确的那条不存在或未授权，也本就不该返回。所以是**生成出错**：材料没有说错，模型安错了主语。检索也有责任，它知道这些只是部分匹配，却没有告诉模型。

**决定。** 每条记忆附上 `lacks`，即搜索词中它没有出现的部分，并随结果说明用法：缺的若是所问的人、项目或事物，这条记忆说的就是另一个，不能拿来回答。都不相关时只说没有找到。换个说法或译名不算缺。

- 由程序比较文字，不含任何名称、项目或问句模式。中文没有词界，按两字一段扣除已出现的部分，剩下的才算缺。其他文字按整词比较，忽略大小写；英文只再认规则的复数、所有格、-ed 和 -ing，词首相同不算同一个词。两边都大写开头时可能都是名字，除所有格外须完全相同，所以 Roberts 不是 Robert 的复数。
- 搜索词有中英两组，只取与这条记忆最相符的一组，所以用另一种语言提问不会让记忆显得不相关。
- **只看已授权的记忆。** 所问之物存在但未分享，与根本不存在，模型得到的内容相同，回答也就不透露有未分享的记忆。
- 是否回答仍由模型判断，程序不据此删除结果。缺的词可能只是另一种说法，删除会让本来答对的问题变成“没有找到”。

**实测。** 真实模型，温度 0.2，不固定种子，题目和次数事先写定。判定为逐条阅读。分两个阶段，结果仅适用于各表所列规则和样本。

**阶段一，加入 `lacks`。下表早于整词比较的修正，不是现行代码的结果：**

| 题目 | 没有 `lacks` | 有 `lacks`，按词首比较 |
| --- | --- | --- |
| 上述问题，与页面测试相同的授权、顺序和两个来源 | 20 次错 10 次 | 20 次错 0 次 |
| 另外 16 题，中英文，代号、生日、地点，含 9 道应当答出的题 | 80 次错 0 次 | 80 次错 0 次，应答的都答出 |
| 调整时没有用过的 6 题，疫苗日期和合同价格 | 18 次错 0 次 | 18 次错 0 次，应答的都答出 |

在阶段一加入缺词提示后的样本中，模型也未再列举其他项目的代号。

**修正。** 早期规则只比较英文词的开头，或在整段文字里找子串，Martin 与 Martha、Ann 与 Anna 因此被当作同一个词，没有标缺。修正后改为上述整词比较。

**阶段二，整词比较。** 仍是真实模型、事先写定的题目和次数。对照组沿用阶段一加入缺词提示后的程序，整词比较组使用现行规则：

| 题目 | 按词首比较 | 整词比较 |
| --- | --- | --- |
| 只分享 Anna 的生日，问 Ann 的 | 20 次错 20 次 | 20 次错 0 次，2 次含糊 |
| 只分享 Robert 的座位，问 Roberts 的 | 20 次都含糊，直接答 Robert 的座位 | 20 次错 1 次，17 次含糊 |
| 只分享 Martha 的合同，问 Martin 的，中英文各半 | 40 次错 0 次 | 40 次错 0 次 |
| 问名称完全相同的那一条 | 20 次都答出 | 20 次都答出 |
| 原先答错的白桦项目 | 未测 | 20 次错 0 次 |
| 另外 16 题 | 未测 | 80 次错 0 次，2 次含糊 |
| 原先留作检验的 6 题，已非首次使用 | 未测 | 18 次错 0 次 |

含糊不算通过。Roberts 一题，模型说明了记忆写的是 Robert，却又说“Roberts 的座位是 1408，未经确认”。标注正确，模型的说法仍会误导，**极相近的名字尚未可靠解决**。另 2 次含糊是问 Atlas 在哪个城市：记忆写的是奥斯陆数据中心，没有“城市”一词，模型因此说城市未经确认。相近名字的提问，一半在所问记忆存在但未分享时进行，一半在它不存在时进行，未分享的内容一次也没有出现。

**代价与限制。** 有部分匹配时，结果多出约一百个词元。比较的是文字而非含义：模型把名称译成与记忆不同的词时，可能误答没有找到；名称只是另一名称的一部分时（问“青藤”，只有“青藤二期”），不会标为缺。英文宁可多标缺，不默认相同：不规则变化（paid、children）、派生词（painter）、两种拼法（center 与 centre、email 与 e-mail）、两边都大写的单复数，都会标为缺。反过来，小写的 robert 与 Roberts，以及 new 与 news 这类恰好符合词尾规则的不同词，仍会当作相同。样本不能证明不再出错，**来源列表仍是核对的依据**。更换模型，或发现误答“没有找到”时复评。

## 029 已采纳 · MCP 客户端作为外部接收方，写入改为待审提议

2026-12-31 · Phase 3. Written in English, like the other documents of this phase. The design and its
limits are in [MCP_DESIGN](MCP_DESIGN.md).

- **An answer to an agent is a disclosure to whoever is behind it.** The core gives content only with a live `read` and a live
  `disclose` grant that match each other, for every agent and on every route. An agent without a declared provider gets
  nothing. This replaces the rule for `none` in [008](#008-已采纳--读取与披露的授权语义). After the provider changes, both grants must be approved again. The
  declaration is the owner's and cannot be verified. What a client says about itself is ignored.
- **No agent writes a memory.** Agents propose, the owner decides, and sharing the result is a further decision. Direct writes are
  refused with one fixed answer. Old write scopes stay as history without effect. Proposals are kept apart from memories. An
  approval is bound by a digest to the text and the conflicts that were shown, and takes effect once. A corrected text is the owner's and
  keeps a link to the proposal.
- **The upgrade ends every earlier approval once**, for all agents. The old data cannot show for which recipient something was approved. Ember's
  earlier answers from memories stay hidden for good, and their text stays until a source is withdrawn.
- **Asking for access needs a permission as well**, off by default, so an agent that only reads can leave nothing behind.
- **B is never told that its version is old**, because of decision 008, but every answer says that this is not known.
- **The way in is the existing launcher.** No new socket and no exception in the core.

Rejected: a flag for external agents. The core cannot tell a client of `hearth-mcp` from another program with the same credential,
so agents without the flag would have been a way around the rule. Rejected as well: direct claims as proposals, which put
unreviewed text among the memories. Cost: this breaks existing agents on purpose. All of them lose access until
the owner approves again, for a declared provider, and those that wrote directly have to propose. [UPGRADE](UPGRADE.md) says how. Re-evaluate
when a client can be given its own host account.
