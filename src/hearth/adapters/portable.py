"""Portable snapshot bundle format.

Bundle layout (ZIP container)::

    manifest.json
    tables/00000.jsonl
    tables/00001.jsonl
    ...

``manifest.json`` is the versioned integrity manifest.  It stores snapshot
metadata, per-table filenames, row counts, byte sizes and SHA-256 digests, plus
a digest over the manifest's own semantic content.  Rows are opaque JSON
objects and are round-tripped without interpreting or dropping fields.

The portable adapter is file-only: it never touches storage or permissions.
The core must exclude credentials/token hashes from the snapshot and must reset
grants/confirmation state when applying an imported snapshot.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import stat
import tempfile
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from hearth.contracts import BundleError, PortableSnapshot

BUNDLE_FORMAT = "hearth-portable-bundle"
BUNDLE_FORMAT_VERSION = 1
MANIFEST_PATH = "manifest.json"
TABLE_PATH_RE = re.compile(r"^tables/[0-9]{5}\.jsonl$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

MAX_BUNDLE_BYTES = 256 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_ENTRIES = 4096

_SAFETY = {
    "contains_credentials": False,
    "contains_token_hashes": False,
    "imported_grants_active": False,
    "imported_content_confirmed": False,
    "requires_fresh_owner_approval": True,
}

_FORBIDDEN_TABLE_NAMES = frozenset(
    {
        "api_key",
        "api_keys",
        "credential",
        "credentials",
        "oauth_token",
        "oauth_tokens",
        "password",
        "passwords",
        "provider_credential",
        "provider_credentials",
        "secret",
        "secrets",
        "token",
        "token_hash",
        "token_hashes",
        "tokens",
    }
)

_MANIFEST_KEYS = frozenset({"format", "format_version", "snapshot", "tables", "safety", "integrity"})
_SNAPSHOT_KEYS = frozenset({"format_version", "exported_at"})
_TABLE_KEYS = frozenset({"name", "path", "row_count", "bytes", "sha256"})
_INTEGRITY_KEYS = frozenset({"algorithm", "content_digest"})


def write_bundle(snapshot: PortableSnapshot, destination: Path) -> None:
    """Write ``snapshot`` atomically to ``destination`` (mode 0600, no overwrite)."""

    with staged_bundle(destination) as fd:
        write_bundle_fd(snapshot, fd)


def write_bundle_fd(snapshot: PortableSnapshot, fd: int) -> None:
    """Write ``snapshot`` to an empty, private regular file. Does not close ``fd``.

    The caller publishes the file only after this returns.
    """

    file_stat = _regular_file(fd)
    if file_stat.st_size:
        raise BundleError("destination_not_empty", "destination file is not empty")
    if file_stat.st_mode & 0o077:
        raise BundleError("destination_not_private", "destination file must have mode 0600")
    manifest_bytes, table_entries = _build_bundle_parts(snapshot)
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        with os.fdopen(fd, "wb", closefd=False) as handle:
            _write_zip_entries(handle, manifest_bytes, table_entries)
            handle.flush()
            os.fsync(fd)
    except Exception as exc:
        raise BundleError("write_failed", f"failed to write bundle: {type(exc).__name__}") from exc


@contextmanager
def staged_bundle(destination: Path) -> Iterator[int]:
    """Yield a new 0600 file, published as ``destination`` only on success.

    Nothing is ever overwritten, and a failure inside the block leaves no file.
    """

    dest = Path(destination)
    if "\x00" in str(dest):
        raise BundleError("invalid_destination", "destination contains a NUL byte")
    if os.path.lexists(dest):
        raise BundleError("destination_exists", "destination already exists")
    parent = dest.parent
    if not parent.is_dir():
        raise BundleError("invalid_destination", "destination parent is not a directory")

    try:
        # mkstemp creates the file with mode 0600.
        fd, temp_path = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(parent))
    except OSError as exc:
        raise BundleError("write_failed", f"could not create bundle: {exc.strerror or exc}") from exc
    try:
        yield fd
        try:
            os.link(temp_path, dest)
        except FileExistsError as exc:
            raise BundleError("destination_exists", "destination already exists") from exc
        except OSError as exc:
            raise BundleError("write_failed", f"could not publish bundle: {exc.strerror or exc}") from exc
        # Best-effort directory durability; the rename-like link is already atomic.
        try:
            dir_fd = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        os.close(fd)
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def read_bundle(source: Path) -> PortableSnapshot:
    """Validate and read a portable snapshot bundle, returning nothing partial."""

    fd = open_bundle(source)
    try:
        return read_bundle_fd(fd)
    finally:
        os.close(fd)


def open_bundle(source: Path) -> int:
    """Open a bundle for reading without blocking on a FIFO. The caller closes it."""

    src = Path(source)
    if "\x00" in str(src):
        raise BundleError("invalid_source", "source path contains a NUL byte")
    try:
        return os.open(src, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError as exc:
        raise BundleError("not_found", "bundle does not exist") from exc
    except IsADirectoryError as exc:
        raise BundleError("not_a_file", "bundle source is a directory") from exc
    except OSError as exc:
        raise BundleError("read_failed", f"could not open bundle: {exc.strerror or exc}") from exc


def read_bundle_fd(fd: int) -> PortableSnapshot:
    """Validate and read the bundle behind ``fd``. Does not close ``fd``."""

    if _regular_file(fd).st_size > MAX_BUNDLE_BYTES:
        raise BundleError("too_large", f"bundle exceeds {MAX_BUNDLE_BYTES} bytes")
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        handle = os.fdopen(fd, "rb", closefd=False)
    except OSError as exc:
        raise BundleError("read_failed", "could not open bundle stream") from exc
    with handle:
        return _read_bundle_handle(handle)


def _regular_file(fd: int) -> os.stat_result:
    try:
        file_stat = os.fstat(fd)
    except OSError as exc:
        raise BundleError("read_failed", "could not inspect bundle") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise BundleError("not_a_file", "bundle is not a regular file")
    return file_stat


def _read_bundle_handle(handle: Any) -> PortableSnapshot:
    try:
        archive = zipfile.ZipFile(handle, "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError) as exc:
        raise BundleError("invalid_archive", "bundle is not a valid ZIP archive") from exc
    with archive:
        try:
            infos = archive.infolist()
        except (zipfile.BadZipFile, ValueError, OSError) as exc:
            raise BundleError("invalid_archive", "could not list bundle entries") from exc
        if len(infos) > MAX_ENTRIES:
            raise BundleError("too_large", f"bundle contains more than {MAX_ENTRIES} entries")
        names: list[str] = []
        by_name: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            _validate_archive_path(info.filename)
            if info.filename in by_name:
                raise BundleError("duplicate_entry", "bundle contains duplicate entry names")
            if info.is_dir():
                raise BundleError("path_invalid", "bundle contains a directory entry")
            if info.flag_bits & 0x1:
                raise BundleError("encrypted_entry", "encrypted bundle entries are unsupported")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise BundleError("invalid_archive", "unsupported ZIP compression method")
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                raise BundleError("path_invalid", "bundle contains a symbolic link entry")
            names.append(info.filename)
            by_name[info.filename] = info

        if MANIFEST_PATH not in by_name:
            raise BundleError("manifest_missing", "bundle has no manifest.json")
        manifest_info = by_name[MANIFEST_PATH]
        if manifest_info.file_size > MAX_MANIFEST_BYTES:
            raise BundleError("too_large", "manifest exceeds size limit")
        manifest_bytes = _read_entry_bytes(
            archive, manifest_info, MAX_MANIFEST_BYTES, "manifest_invalid"
        )
        manifest = _parse_manifest(manifest_bytes)
        snapshot_meta = manifest["snapshot"]
        table_descriptors = manifest["tables"]

        expected_paths = {MANIFEST_PATH}
        for descriptor in table_descriptors:
            expected_paths.add(descriptor["path"])
        actual_paths = set(names)
        unexpected = actual_paths - expected_paths
        if unexpected:
            raise BundleError("unexpected_entry", "bundle contains an unlisted entry")
        missing = expected_paths - actual_paths
        if missing:
            raise BundleError("missing_entry", "bundle is missing a listed table entry")

        total_uncompressed = 0
        tables: dict[str, list[dict[str, object]]] = {}
        for descriptor in table_descriptors:
            info = by_name[descriptor["path"]]
            declared_bytes = descriptor["bytes"]
            if info.file_size != declared_bytes:
                raise BundleError("size_mismatch", "table entry size does not match manifest")
            if declared_bytes > MAX_UNCOMPRESSED_BYTES:
                raise BundleError("too_large", "table exceeds size limit")
            total_uncompressed += declared_bytes
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                raise BundleError("too_large", "bundle uncompressed size exceeds limit")
            data = _read_entry_bytes(
                archive, info, declared_bytes, "size_mismatch"
            )
            if len(data) != declared_bytes:
                raise BundleError("size_mismatch", "table entry size does not match manifest")
            digest = hashlib.sha256(data).hexdigest()
            if not hmac.compare_digest(digest, descriptor["sha256"]):
                raise BundleError("checksum_mismatch", "table checksum does not match manifest")
            rows = _decode_rows(data, descriptor["name"])
            if len(rows) != descriptor["row_count"]:
                raise BundleError("count_mismatch", "table row count does not match manifest")
            tables[descriptor["name"]] = rows

        return PortableSnapshot(
            format_version=snapshot_meta["format_version"],
            exported_at=snapshot_meta["exported_at"],
            tables=tables,
        )


def _build_bundle_parts(
    snapshot: PortableSnapshot,
) -> tuple[bytes, list[tuple[str, bytes]]]:
    _validate_snapshot(snapshot)
    table_names = sorted(snapshot.tables.keys())
    descriptors: list[dict[str, object]] = []
    table_entries: list[tuple[str, bytes]] = []

    for index, name in enumerate(table_names):
        rows = snapshot.tables[name]
        data = _encode_rows(rows, name)
        path = f"tables/{index:05d}.jsonl"
        descriptors.append(
            {
                "name": name,
                "path": path,
                "row_count": len(rows),
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
        table_entries.append((path, data))

    if sum(len(data) for _, data in table_entries) > MAX_UNCOMPRESSED_BYTES:
        raise BundleError("too_large", "snapshot exceeds the size read_bundle accepts")

    snapshot_meta = {
        "format_version": snapshot.format_version,
        "exported_at": snapshot.exported_at,
    }
    manifest: dict[str, Any] = {
        "format": BUNDLE_FORMAT,
        "format_version": BUNDLE_FORMAT_VERSION,
        "snapshot": snapshot_meta,
        "tables": descriptors,
        "safety": dict(_SAFETY),
        "integrity": {"algorithm": "sha256", "content_digest": ""},
    }
    manifest["integrity"]["content_digest"] = _manifest_content_digest(manifest)
    manifest_bytes = (
        json.dumps(
            manifest,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        + b"\n"
    )
    return manifest_bytes, table_entries


def _write_zip_entries(
    handle: Any,
    manifest_bytes: bytes,
    table_entries: list[tuple[str, bytes]],
) -> None:
    with zipfile.ZipFile(handle, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for path, data in [(MANIFEST_PATH, manifest_bytes), *table_entries]:
            info = zipfile.ZipInfo(filename=path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(info, data)


def _validate_snapshot(snapshot: PortableSnapshot) -> None:
    if not isinstance(snapshot, PortableSnapshot):
        raise BundleError("invalid_snapshot", "snapshot is not a PortableSnapshot")
    version = snapshot.format_version
    if type(version) is not int:
        raise BundleError("invalid_snapshot", "format_version must be an integer")
    if version != BUNDLE_FORMAT_VERSION:
        raise BundleError("unsupported_version", f"unsupported snapshot format_version {version}")
    if not isinstance(snapshot.exported_at, str) or not snapshot.exported_at.strip():
        raise BundleError("invalid_snapshot", "exported_at must be a non-empty string")
    if not isinstance(snapshot.tables, dict):
        raise BundleError("invalid_snapshot", "tables must be a dict")
    for name, rows in snapshot.tables.items():
        if not isinstance(name, str):
            raise BundleError("invalid_snapshot", "table names must be strings")
        _check_table_name(name)
        if not isinstance(rows, list):
            raise BundleError("invalid_snapshot", f"table {name!r} rows must be a list")
        for row_index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise BundleError(
                    "invalid_snapshot", f"table {name!r} row {row_index} must be an object"
                )
            try:
                _validate_json_value(row, f"{name!r}[{row_index}]")
            except RecursionError as exc:
                raise BundleError(
                    "invalid_snapshot", f"table {name!r} row {row_index} is nested too deeply"
                ) from exc


def _check_table_name(name: str) -> None:
    if not name or not name.strip():
        raise BundleError("invalid_snapshot", "table name must not be empty")
    if "\x00" in name:
        raise BundleError("invalid_snapshot", "table name contains a NUL byte")
    normalized = name.strip().lower().replace("-", "_").replace(" ", "_")
    if (
        normalized in _FORBIDDEN_TABLE_NAMES
        or "credential" in normalized
        or "password" in normalized
        or "secret" in normalized
        or normalized.endswith("token_hash")
        or normalized.endswith("token_hashes")
    ):
        raise BundleError(
            "forbidden_table",
            f"credential or token table {name!r} must not be included in a bundle",
        )


def _validate_json_value(value: Any, path: str, seen: set[int] | None = None) -> None:
    if seen is None:
        seen = set()
    if isinstance(value, str):
        _validate_text(value, path)
        return
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise BundleError("invalid_snapshot", f"{path}: non-finite numbers are not JSON-safe")
        return
    if isinstance(value, (list, dict)):
        marker = id(value)
        if marker in seen:
            raise BundleError("invalid_snapshot", f"{path}: cyclic structures are not JSON-safe")
        seen.add(marker)
        try:
            if isinstance(value, list):
                for index, item in enumerate(value):
                    _validate_json_value(item, f"{path}[{index}]", seen)
            else:
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise BundleError(
                            "invalid_snapshot", f"{path}: object keys must be strings"
                        )
                    _validate_text(key, f"{path} key")
                    _validate_json_value(item, f"{path}.{key}", seen)
        finally:
            seen.remove(marker)
        return
    raise BundleError(
        "invalid_snapshot",
        f"{path}: value of type {type(value).__name__} is not JSON-safe",
    )


def _validate_text(value: str, path: str) -> None:
    for char in value:
        if "\ud800" <= char <= "\udfff":
            raise BundleError("invalid_snapshot", f"{path}: string contains an unpaired surrogate")


def _encode_rows(rows: list[dict[str, object]], table_name: str) -> bytes:
    lines: list[str] = []
    for row in rows:
        try:
            line = json.dumps(
                row,
                ensure_ascii=False,
                sort_keys=False,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError, RecursionError) as exc:
            raise BundleError(
                "invalid_snapshot", f"table {table_name!r} contains a non-JSON row"
            ) from exc
        lines.append(line)
    if not lines:
        return b""
    try:
        return ("\n".join(lines) + "\n").encode("utf-8")
    except UnicodeEncodeError as exc:
        raise BundleError(
            "invalid_snapshot", f"table {table_name!r} contains invalid Unicode"
        ) from exc


def _manifest_content_digest(manifest: dict[str, Any]) -> str:
    payload = {
        "format": manifest["format"],
        "format_version": manifest["format_version"],
        "snapshot": manifest["snapshot"],
        "tables": manifest["tables"],
        "safety": manifest["safety"],
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_manifest(data: bytes) -> dict[str, Any]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BundleError("manifest_invalid", "manifest is not valid UTF-8") from exc
    try:
        manifest = json.loads(
            text,
            object_pairs_hook=_no_duplicate_object,
            parse_constant=_reject_json_constant,
        )
    except (ValueError, RecursionError) as exc:
        raise BundleError("manifest_invalid", "manifest is not valid JSON") from exc
    if not isinstance(manifest, dict):
        raise BundleError("manifest_invalid", "manifest must be a JSON object")
    if manifest.get("format") != BUNDLE_FORMAT:
        raise BundleError("manifest_invalid", "unrecognized bundle format")
    version = manifest.get("format_version")
    if type(version) is not int:
        raise BundleError("manifest_invalid", "bundle format_version must be an integer")
    if version != BUNDLE_FORMAT_VERSION:
        raise BundleError("unsupported_version", f"unsupported bundle format_version {version}")
    if set(manifest.keys()) != _MANIFEST_KEYS:
        raise BundleError("manifest_invalid", "manifest has missing or unexpected fields")

    snapshot_meta = manifest["snapshot"]
    if not isinstance(snapshot_meta, dict) or set(snapshot_meta.keys()) != _SNAPSHOT_KEYS:
        raise BundleError("manifest_invalid", "manifest snapshot metadata is invalid")
    snapshot_version = snapshot_meta["format_version"]
    if type(snapshot_version) is not int:
        raise BundleError("manifest_invalid", "snapshot format_version must be an integer")
    if snapshot_version != BUNDLE_FORMAT_VERSION:
        raise BundleError(
            "unsupported_version", f"unsupported snapshot format_version {snapshot_version}"
        )
    if not isinstance(snapshot_meta["exported_at"], str) or not snapshot_meta["exported_at"].strip():
        raise BundleError("manifest_invalid", "exported_at must be a non-empty string")

    tables = manifest["tables"]
    if not isinstance(tables, list):
        raise BundleError("manifest_invalid", "manifest tables must be a list")
    seen_names: set[str] = set()
    seen_paths: set[str] = set()
    for descriptor in tables:
        if not isinstance(descriptor, dict) or set(descriptor.keys()) != _TABLE_KEYS:
            raise BundleError("manifest_invalid", "table descriptor is invalid")
        name = descriptor["name"]
        path = descriptor["path"]
        row_count = descriptor["row_count"]
        byte_count = descriptor["bytes"]
        digest = descriptor["sha256"]
        if not isinstance(name, str):
            raise BundleError("manifest_invalid", "table name must be a string")
        _check_table_name(name)
        if name in seen_names:
            raise BundleError("manifest_invalid", "duplicate table name in manifest")
        seen_names.add(name)
        if not isinstance(path, str) or not TABLE_PATH_RE.fullmatch(path):
            raise BundleError("path_invalid", "table path does not match bundle layout")
        if path in seen_paths:
            raise BundleError("manifest_invalid", "duplicate table path in manifest")
        seen_paths.add(path)
        if type(row_count) is not int or row_count < 0:
            raise BundleError("manifest_invalid", "table row_count must be a non-negative integer")
        if type(byte_count) is not int or byte_count < 0:
            raise BundleError("manifest_invalid", "table bytes must be a non-negative integer")
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise BundleError("manifest_invalid", "table sha256 must be lowercase hex")

    safety = manifest["safety"]
    if not isinstance(safety, dict) or set(safety.keys()) != set(_SAFETY.keys()):
        raise BundleError("safety_violation", "manifest safety declaration is invalid")
    for key, expected in _SAFETY.items():
        if safety.get(key) is not expected:
            raise BundleError("safety_violation", f"manifest safety policy violated: {key}")

    integrity = manifest["integrity"]
    if not isinstance(integrity, dict) or set(integrity.keys()) != _INTEGRITY_KEYS:
        raise BundleError("manifest_invalid", "manifest integrity section is invalid")
    if integrity["algorithm"] != "sha256":
        raise BundleError("manifest_invalid", "only sha256 integrity is supported")
    claimed_digest = integrity["content_digest"]
    if not isinstance(claimed_digest, str) or not SHA256_RE.fullmatch(claimed_digest):
        raise BundleError("manifest_invalid", "manifest content_digest must be lowercase hex")
    expected_digest = _manifest_content_digest(manifest)
    if not hmac.compare_digest(claimed_digest, expected_digest):
        raise BundleError("manifest_tampered", "manifest content digest does not match")

    return manifest


def _validate_archive_path(path: str) -> None:
    if not isinstance(path, str) or not path:
        raise BundleError("path_invalid", "bundle entry path is empty")
    if "\x00" in path or "\\" in path or path.startswith("/"):
        raise BundleError("path_invalid", "bundle entry path is unsafe")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise BundleError("path_invalid", "bundle entry path contains traversal segments")


def _read_entry_bytes(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    limit: int,
    overflow_code: str,
) -> bytes:
    if info.file_size > limit:
        raise BundleError(overflow_code, "bundle entry exceeds declared or allowed size")
    try:
        with archive.open(info, "r") as member:
            data = member.read(limit + 1)
    except BundleError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        NotImplementedError,
        RuntimeError,
        ValueError,
        OSError,
        EOFError,
        zlib.error,
    ) as exc:
        raise BundleError("invalid_archive", "could not read bundle entry") from exc
    if len(data) > limit:
        raise BundleError(overflow_code, "bundle entry exceeds declared or allowed size")
    return data


def _decode_rows(data: bytes, table_name: str) -> list[dict[str, object]]:
    if not data:
        return []
    if not data.endswith(b"\n"):
        raise BundleError("invalid_table", f"table {table_name!r} is not newline-terminated JSONL")
    rows: list[dict[str, object]] = []
    for line_number, raw_line in enumerate(data[:-1].split(b"\n"), 1):
        if not raw_line:
            raise BundleError("invalid_json", f"table {table_name!r} line {line_number} is empty")
        try:
            text = raw_line.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BundleError("invalid_json", f"table {table_name!r} is not valid UTF-8") from exc
        try:
            row = json.loads(
                text,
                object_pairs_hook=_no_duplicate_object,
                parse_constant=_reject_json_constant,
            )
        except (ValueError, RecursionError) as exc:
            raise BundleError(
                "invalid_json", f"table {table_name!r} line {line_number} is not valid JSON"
            ) from exc
        if not isinstance(row, dict):
            raise BundleError(
                "invalid_row", f"table {table_name!r} line {line_number} is not a JSON object"
            )
        try:
            _validate_json_value(row, f"{table_name}[{line_number - 1}]")
        except (BundleError, RecursionError) as exc:
            raise BundleError(
                "invalid_row", f"table {table_name!r} line {line_number} is not JSON-safe"
            ) from exc
        rows.append(row)
    return rows


def _no_duplicate_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key {key!r}")
        result[key] = value
    return result


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")
