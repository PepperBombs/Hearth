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

真实宿主账户和实际的 Agent 产品仍未验证。能使用 sudo 或以外层账户（外层宿主用户）运行的 Agent 仍可绕过，因为该账户拥有命名空间的映射。因此**仍禁止接入真实数据**。测试在缺少前提的主机上会显示跳过，按未验证计。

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
