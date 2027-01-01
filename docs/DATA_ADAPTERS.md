# Data adapters

Implemented and connected to the core. The adapters only read and write files. They do not touch the database and do not decide about permissions. The shared types `MarkdownRecord`, `ScanIssue`, `PortableSnapshot` and `BundleError` all come from `hearth.contracts`. For the trade-offs see [decisions 005 and 009](DECISIONS.md).

## Markdown scan

`hearth.adapters.markdown.scan(root)` yields one `MarkdownRecord` or `ScanIssue` at a time. Bad files do not interrupt the scan.

- Read-only, ordered by POSIX path relative to the root directory. Handles `.md` and `.markdown` in strict UTF-8. At most 1 MiB per file, at most 10,000 files, and a directory depth of at most 64.
- By default the root directory is resolved once. With `canonical=True`, it is opened level by level from `/`, and a link at any level is refused. From there on, directories are opened level by level through directory descriptors. Symbolic links below the root directory are never followed: one that points outside the root is recorded as `symlink_escape`, one that points inside as `symlink_rejected`.
- The core uses `scan_fd(root_fd)`, with the same rules and results. The owner command opens the root directory level by level with `open_root` and passes it in; the adapter does not close it.
- Other issue codes: `invalid_utf8`, `invalid_front_matter`, `file_too_large`, `non_regular_file`, `too_deep`, `too_many_files`, `directory_unreadable`, `read_failed`, `stat_failed`, `root_unavailable`, `root_not_directory`, `invalid_root`.
- `content_hash` is the SHA-256 of the original bytes. `modified_at` is a UTC time with microseconds and `Z`.
- Front matter supports a safe subset of YAML, at most 16,384 characters, and refuses tags, anchors, aliases and duplicate keys. The title is taken from `title` in the front matter, then the first heading (of any level), then the file name. Front matter is untrusted data; status or grant fields in it have no effect.
- Known simplifications: `key: value` in a list item is read as a string, and block scalars lose empty lines and lines that start with `#`. `extract_links` can be very slow on malicious input; the scan does not call it.

### How the core imports

The owner first runs `hearth-owner source-authorize <label> <directory> --scope <scope>`, then `hearth-owner import-markdown <label>`. If the source is not approved or was withdrawn, or the directory was later replaced by a link, no file is read.

| File | Result |
| --- | --- |
| New file | A new memory with status `unverified_import` |
| Content changed | A version is added; old grants do not cover the new version |
| Content unchanged | Nothing is written |
| File gone | Counted in `missing`; no memory is deleted on the owner's behalf |
| A path or content that the owner deleted | Counted in `blocked_by_deletion`, not imported |
| Empty text, text over 65,536 characters, or a title over 200 characters | Recorded as `empty_body`, `body_too_long` or `title_too_long`, not imported |

## Portable bundles

`write_bundle(snapshot, destination)` first writes a temporary 0600 file in the same directory, syncs it, then publishes it with a hard link, and refuses if the destination exists. File systems without hard links return `write_failed`. `read_bundle(source)` checks the container, paths, version, sizes, line counts and digests, and returns only if everything passes. `write_bundle_fd` and `read_bundle_fd` work on files that are already open, with the same rules, and do not close the descriptor. Writing requires an empty regular 0600 file, which `staged_bundle` creates and publishes on success. A bundle may have at most 256 MiB compressed and at most 512 MiB uncompressed.

```text
manifest.json
tables/00000.jsonl
tables/00001.jsonl
...
```

Table files are numbered in order of the table names, with one JSON object per line. The manifest contains `format`, `format_version`, `snapshot`, `tables`, `safety` and `integrity`. For each table it records the name, path, line count, byte count and SHA-256. `content_digest` covers the rest of the manifest. The digests are not signed and cannot prove where a bundle comes from.

The adapters do not interpret the content of rows. They only refuse credential tables by name, as a second check. The real boundary is the allowlist of the core. Format version 1 contains `agents`, `memories`, `memory_versions`, `sources`, `source_revisions`, `grants` and `tombstones`; the columns are defined in `SNAPSHOT_SCHEMAS` in `src/hearth/transfer.py`. A bundle contains the full text of all memories and is not encrypted, so keep it safe.

The commands are `hearth-owner export <file>` and `hearth-owner import <file>`.

## Tests

`tests/test_markdown.py` and `tests/test_portable.py` test the adapters on their own, `tests/test_adapter_descriptors.py` tests the descriptor entry points, `tests/test_adapter_hardening.py` covers the defects found while connecting them, and `tests/test_integration.py` tests the whole path through the owner command. All use synthetic data and the real contract files.
