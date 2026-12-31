# 数据适配器

已实现并接入核心。适配器只读写文件，不接触数据库，也不判断权限。共享类型 `MarkdownRecord`、`ScanIssue`、`PortableSnapshot` 和 `BundleError` 都来自 `hearth.contracts`。取舍见[决策 005 与 009](DECISIONS.md)。

## Markdown 扫描

`hearth.adapters.markdown.scan(root)` 逐条产出 `MarkdownRecord` 或 `ScanIssue`。坏文件不会中断扫描。

- 只读，按相对根目录的 POSIX 路径排序，处理 `.md` 与 `.markdown`，严格 UTF-8。单文件上限 1 MiB，最多 10,000 个文件，目录深度上限 64。
- 根目录默认解析一次。传入 `canonical=True` 时从 `/` 起逐级打开，任何一级是链接都拒绝。之后以目录描述符逐级打开。根目录下的符号链接一律不跟随：指向根外记 `symlink_escape`，指向根内记 `symlink_rejected`。
- 核心使用 `scan_fd(root_fd)`，规则和结果相同。根目录由所有者命令用 `open_root` 逐级打开后传入，适配器不关闭它。
- 其他问题码：`invalid_utf8`、`invalid_front_matter`、`file_too_large`、`non_regular_file`、`too_deep`、`too_many_files`、`directory_unreadable`、`read_failed`、`stat_failed`、`root_unavailable`、`root_not_directory`、`invalid_root`。
- `content_hash` 是原始字节的 SHA-256，`modified_at` 为带微秒和 `Z` 的 UTC 时间。
- Front matter 支持 YAML 的安全子集，上限 16,384 字符，拒绝标签、锚点、别名和重复键。标题依次取 front matter 的 `title`、第一个标题（任意级别）、文件名。Front matter 是不可信数据，其中的状态或授权字段不起作用。
- 已知简化：列表项中的 `键: 值` 读作字符串，块标量会丢失空行和以 `#` 开头的行。`extract_links` 对恶意输入可能很慢，扫描不调用它。

### 核心如何导入

所有者先运行 `hearth-owner source-authorize <标签> <目录> --scope <范围>`，再运行 `hearth-owner import-markdown <标签>`。未批准、已撤销，或目录后来被换成链接时，不读取任何文件。

| 文件 | 结果 |
| --- | --- |
| 新文件 | 新建记忆，状态 `unverified_import` |
| 内容改变 | 追加版本，旧授权不覆盖新版本 |
| 内容未变 | 不写入 |
| 文件消失 | 计入 `missing`，不替所有者删除记忆 |
| 所有者删除过的路径或内容 | 计入 `blocked_by_deletion`，不导入 |
| 正文为空、超过 65,536 字符，或标题超过 200 字符 | 记 `empty_body`、`body_too_long` 或 `title_too_long`，不导入 |

## 可迁移包

`write_bundle(snapshot, destination)` 先写同目录的 0600 临时文件，同步后以硬链接发布，目标存在则拒绝。不支持硬链接的文件系统会返回 `write_failed`。`read_bundle(source)` 校验容器、路径、版本、大小、行数和摘要，全部通过才返回。`write_bundle_fd` 与 `read_bundle_fd` 作用于已打开的文件，规则相同，不关闭描述符。写入要求空的 0600 普通文件，由 `staged_bundle` 新建并在成功后发布。压缩包上限 256 MiB，解压后上限 512 MiB。

```text
manifest.json
tables/00000.jsonl
tables/00001.jsonl
...
```

表文件按表名排序编号，每行一个 JSON 对象。清单含 `format`、`format_version`、`snapshot`、`tables`、`safety` 和 `integrity`。每个表记录名称、路径、行数、字节数和 SHA-256，`content_digest` 覆盖清单其余内容。摘要没有签名，不能证明包的来源。

适配器不解释行内容，只按名称拒绝凭据类的表，作为第二道检查。真正的边界是核心的允许清单。格式版本 1 包含 `agents`、`memories`、`memory_versions`、`sources`、`source_revisions`、`grants` 和 `tombstones`，各列定义见 `src/hearth/transfer.py` 的 `SNAPSHOT_SCHEMAS`。包内有全部记忆正文且未加密，请妥善保管。

命令为 `hearth-owner export <文件>` 和 `hearth-owner import <文件>`。

## 测试

`tests/test_markdown.py` 与 `tests/test_portable.py` 单独测试适配器，`tests/test_adapter_descriptors.py` 测试描述符入口，`tests/test_adapter_hardening.py` 覆盖接入时发现的缺陷，`tests/test_integration.py` 通过所有者命令测试完整路径。均用合成数据和真实契约文件。
