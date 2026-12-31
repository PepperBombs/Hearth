from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

from tests import _bootstrap  # noqa: F401  (must run before hearth.adapters import)

from hearth.adapters import portable
from hearth.adapters.portable import BundleError, read_bundle, write_bundle
from hearth.contracts import PortableSnapshot


EXPORTED_AT = "2026-01-02T03:04:05Z"


def _snapshot(tables: dict[str, list[dict[str, object]]] | None = None, version: int = 1) -> PortableSnapshot:
    if tables is None:
        tables = {
            "records": [
                {
                    "id": "rec-1",
                    # "Chinese title", "First line", "Second line"
                    "title": "\u4e2d\u6587\u6807\u9898",
                    "body": "\u7b2c\u4e00\u884c\n\u7b2c\u4e8c\u884c",
                    "unknown_field": {"nested": [1, 2.5, True, None, "✓"]},
                },
                {"id": "rec-2", "meta": {"emoji": "🦊"}},
            ],
            "deletion_tombstones": [{"id": "rec-old", "deleted_at": "2026-01-01T00:00:00Z"}],
        }
    return PortableSnapshot(format_version=version, exported_at=EXPORTED_AT, tables=tables)


def _content_digest(manifest: dict[str, object]) -> str:
    payload = {
        "format": manifest["format"],
        "format_version": manifest["format_version"],
        "snapshot": manifest["snapshot"],
        "tables": manifest["tables"],
        "safety": manifest["safety"],
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _build_bundle(
    path: Path,
    rows_by_name: dict[str, list[dict[str, object]]] | None = None,
    *,
    raw_tables: dict[str, bytes] | None = None,
    row_counts: dict[str, int] | None = None,
    bundle_version: int = 1,
    snapshot_version: int = 1,
    safety: dict[str, object] | None = None,
    mutate_manifest=None,
    extra_members: dict[str, bytes] | None = None,
    table_path_override: dict[str, str] | None = None,
) -> None:
    rows_by_name = rows_by_name or {}
    raw_tables = raw_tables or {}
    names = sorted(set(rows_by_name.keys()) | set(raw_tables.keys()))
    tables = []
    entries: list[tuple[str, bytes]] = []
    for index, name in enumerate(names):
        if name in raw_tables:
            data = raw_tables[name]
        else:
            rows = rows_by_name[name]
            data = (
                "".join(
                    json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
                    for row in rows
                )
            ).encode("utf-8")
        table_path = (table_path_override or {}).get(name, f"tables/{index:05d}.jsonl")
        if row_counts and name in row_counts:
            count = row_counts[name]
        elif name in rows_by_name:
            count = len(rows_by_name[name])
        else:
            count = len([line for line in data.split(b"\n") if line])
        tables.append(
            {
                "name": name,
                "path": table_path,
                "row_count": count,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
        entries.append((table_path, data))
    manifest: dict[str, Any] = {
        "format": "hearth-portable-bundle",
        "format_version": bundle_version,
        "snapshot": {"format_version": snapshot_version, "exported_at": EXPORTED_AT},
        "tables": tables,
        "safety": dict(
            safety
            if safety is not None
            else {
                "contains_credentials": False,
                "contains_token_hashes": False,
                "imported_grants_active": False,
                "imported_content_confirmed": False,
                "requires_fresh_owner_approval": True,
            }
        ),
        "integrity": {"algorithm": "sha256", "content_digest": "0" * 64},
    }
    if mutate_manifest is not None:
        mutate_manifest(manifest)
    manifest["integrity"]["content_digest"] = _content_digest(manifest)
    manifest_bytes = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", manifest_bytes)
        for entry_path, data in entries:
            archive.writestr(entry_path, data)
        for entry_path, data in (extra_members or {}).items():
            archive.writestr(entry_path, data)


def _rewrite_members(path: Path, transform) -> None:
    with zipfile.ZipFile(path, "r") as archive:
        members = [(info.filename, archive.read(info)) for info in archive.infolist()]
    members = transform(members)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            archive.writestr(name, data)


class PortableBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="hearth-portable-test-")
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_roundtrip_preserves_tables_rows_unknown_fields_and_unicode(self) -> None:
        snapshot = _snapshot()
        # A table "notes" with "content": "Chinese"
        snapshot.tables["\u7b14\u8bb0"] = [{"\u5185\u5bb9": "\u4e2d\u6587", "nested": {"a": [None, True, 1, 2.5]}}]
        dest = self.dir / "export.hearth.zip"
        write_bundle(snapshot, dest)

        self.assertTrue(dest.is_file())
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
        self.assertEqual(read_bundle(dest), snapshot)

        with zipfile.ZipFile(dest, "r") as archive:
            names = archive.namelist()
            self.assertEqual(names[0], "manifest.json")
            self.assertEqual(len(names), 4)
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["format"], "hearth-portable-bundle")
            self.assertEqual(manifest["format_version"], 1)
            self.assertEqual(manifest["snapshot"]["format_version"], 1)
            self.assertEqual(manifest["snapshot"]["exported_at"], EXPORTED_AT)
            self.assertEqual(manifest["safety"]["contains_credentials"], False)
            self.assertEqual(manifest["safety"]["contains_token_hashes"], False)
            self.assertEqual(manifest["safety"]["imported_grants_active"], False)
            self.assertEqual(manifest["safety"]["requires_fresh_owner_approval"], True)
            for descriptor in manifest["tables"]:
                data = archive.read(descriptor["path"])
                self.assertEqual(len(data), descriptor["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), descriptor["sha256"])
                self.assertEqual(len(data.split(b"\n")) - (1 if data else 0), descriptor["row_count"])

    def test_write_refuses_overwrite_and_keeps_existing_bytes(self) -> None:
        dest = self.dir / "existing.hearth.zip"
        write_bundle(_snapshot(), dest)
        before = dest.read_bytes()
        with self.assertRaises(BundleError) as caught:
            write_bundle(_snapshot({"records": [{"id": "new"}]}), dest)
        self.assertEqual(caught.exception.code, "destination_exists")
        self.assertEqual(dest.read_bytes(), before)
        leftovers = [p.name for p in self.dir.iterdir() if p.name.startswith(".existing.hearth.zip.")]
        self.assertEqual(leftovers, [])

    def test_write_rejects_unsupported_version_and_non_json_snapshot(self) -> None:
        dest = self.dir / "bad.hearth.zip"
        with self.assertRaises(BundleError) as caught:
            write_bundle(_snapshot(version=2), dest)
        self.assertEqual(caught.exception.code, "unsupported_version")
        self.assertFalse(dest.exists())

        bad_snapshots: list[Any] = [
            {"records": [{"value": {1, 2}}]},
            {"records": [{"value": float("nan")}]},
            {"records": [{"value": {1: "int key"}}]},
            {"records": [["not", "an", "object"]]},
            {"credentials": [{"user": "a", "password": "secret"}]},
            {"token_hashes": [{"hash": "a" * 64}]},
        ]
        for tables in bad_snapshots:
            with self.subTest(tables=list(tables)):
                with self.assertRaises(BundleError):
                    write_bundle(_snapshot(tables), dest)
                self.assertFalse(dest.exists())

    def test_failure_mid_write_cleans_temp_and_creates_no_destination(self) -> None:
        dest = self.dir / "failed.hearth.zip"

        def fail_after_partial(handle, manifest_bytes, table_entries):
            handle.write(b"partial zip bytes")
            raise RuntimeError("simulated disk failure")

        with mock.patch("hearth.adapters.portable._write_zip_entries", side_effect=fail_after_partial):
            with self.assertRaises(BundleError) as caught:
                write_bundle(_snapshot(), dest)
        self.assertEqual(caught.exception.code, "write_failed")
        self.assertFalse(dest.exists())
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_tampered_and_corrupted_bundles_are_rejected(self) -> None:
        valid = self.dir / "valid.hearth.zip"
        write_bundle(_snapshot(), valid)

        def copy(name: str) -> Path:
            target = self.dir / name
            target.write_bytes(valid.read_bytes())
            return target

        # Same-length byte tamper in table content -> checksum mismatch.
        tampered_table = copy("tampered-table.zip")
        _rewrite_members(
            tampered_table,
            lambda members: [
                (
                    name,
                    data.replace("rec-1".encode(), "rec-X".encode())
                    if name.endswith(".jsonl")
                    else data,
                )
                for name, data in members
            ],
        )
        with self.assertRaises(BundleError) as caught:
            read_bundle(tampered_table)
        self.assertEqual(caught.exception.code, "checksum_mismatch")

        # Size change -> size mismatch.
        resized = copy("resized-table.zip")
        _rewrite_members(
            resized,
            lambda members: [
                (name, data[:-1] if name.endswith(".jsonl") else data) for name, data in members
            ],
        )
        with self.assertRaises(BundleError) as caught:
            read_bundle(resized)
        self.assertEqual(caught.exception.code, "size_mismatch")

        # Manifest field tampered without updating manifest digest.
        tampered_manifest = copy("tampered-manifest.zip")

        def mutate_exported_at(members):
            out = []
            for name, data in members:
                if name == "manifest.json":
                    manifest = json.loads(data)
                    manifest["snapshot"]["exported_at"] = "2030-01-01T00:00:00Z"
                    data = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
                out.append((name, data))
            return out

        _rewrite_members(tampered_manifest, mutate_exported_at)
        with self.assertRaises(BundleError) as caught:
            read_bundle(tampered_manifest)
        self.assertEqual(caught.exception.code, "manifest_tampered")

        # Missing / unexpected entries.
        missing = copy("missing-entry.zip")
        _rewrite_members(missing, lambda members: [(n, d) for n, d in members if n == "manifest.json"])
        with self.assertRaises(BundleError) as caught:
            read_bundle(missing)
        self.assertEqual(caught.exception.code, "missing_entry")

        unexpected = copy("unexpected-entry.zip")
        _rewrite_members(unexpected, lambda members: members + [("tables/00099.jsonl", b"")])
        with self.assertRaises(BundleError) as caught:
            read_bundle(unexpected)
        self.assertEqual(caught.exception.code, "unexpected_entry")

        # Corrupt container and missing file.
        not_zip = self.dir / "not-zip.zip"
        not_zip.write_bytes(b"this is not a zip archive")
        with self.assertRaises(BundleError) as caught:
            read_bundle(not_zip)
        self.assertEqual(caught.exception.code, "invalid_archive")

        with self.assertRaises(BundleError) as caught:
            read_bundle(self.dir / "does-not-exist.zip")
        self.assertEqual(caught.exception.code, "not_found")

        with self.assertRaises(BundleError) as caught:
            read_bundle(self.dir)
        self.assertEqual(caught.exception.code, "not_a_file")

    def test_unsafe_paths_and_duplicate_entries_are_rejected(self) -> None:
        traversal = self.dir / "traversal.zip"
        _build_bundle(traversal, {"records": [{"id": "1"}]}, extra_members={"../escape.txt": b"x"})
        with self.assertRaises(BundleError) as caught:
            read_bundle(traversal)
        self.assertEqual(caught.exception.code, "path_invalid")

        absolute = self.dir / "absolute.zip"
        _build_bundle(absolute, {"records": [{"id": "1"}]}, extra_members={"/etc/passwd": b"x"})
        with self.assertRaises(BundleError) as caught:
            read_bundle(absolute)
        self.assertEqual(caught.exception.code, "path_invalid")

        backslash = self.dir / "backslash.zip"
        _build_bundle(backslash, {"records": [{"id": "1"}]}, extra_members={"tables\\x.jsonl": b"x"})
        with self.assertRaises(BundleError) as caught:
            read_bundle(backslash)
        self.assertEqual(caught.exception.code, "path_invalid")

        duplicate = self.dir / "duplicate.zip"
        with zipfile.ZipFile(duplicate, "w") as archive:
            archive.writestr("manifest.json", b"{}")
            archive.writestr("manifest.json", b"{}")
        with self.assertRaises(BundleError) as caught:
            read_bundle(duplicate)
        self.assertEqual(caught.exception.code, "duplicate_entry")

        symlink_entry = self.dir / "symlink-entry.zip"
        with zipfile.ZipFile(symlink_entry, "w") as archive:
            info = zipfile.ZipInfo("manifest.json")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, b"{}")
        with self.assertRaises(BundleError) as caught:
            read_bundle(symlink_entry)
        self.assertEqual(caught.exception.code, "path_invalid")

    def test_version_safety_and_manifest_validation(self) -> None:
        unsupported_bundle = self.dir / "v2-bundle.zip"
        _build_bundle(unsupported_bundle, {"records": [{"id": "1"}]}, bundle_version=2)
        with self.assertRaises(BundleError) as caught:
            read_bundle(unsupported_bundle)
        self.assertEqual(caught.exception.code, "unsupported_version")

        unsupported_snapshot = self.dir / "v2-snapshot.zip"
        _build_bundle(unsupported_snapshot, {"records": [{"id": "1"}]}, snapshot_version=2)
        with self.assertRaises(BundleError) as caught:
            read_bundle(unsupported_snapshot)
        self.assertEqual(caught.exception.code, "unsupported_version")

        bad_safety = self.dir / "bad-safety.zip"
        _build_bundle(
            bad_safety,
            {"records": [{"id": "1"}]},
            safety={
                "contains_credentials": True,
                "contains_token_hashes": False,
                "imported_grants_active": False,
                "imported_content_confirmed": False,
                "requires_fresh_owner_approval": True,
            },
        )
        with self.assertRaises(BundleError) as caught:
            read_bundle(bad_safety)
        self.assertEqual(caught.exception.code, "safety_violation")

        forbidden = self.dir / "forbidden-table.zip"
        _build_bundle(forbidden, {"credentials": [{"id": "1"}]})
        with self.assertRaises(BundleError) as caught:
            read_bundle(forbidden)
        self.assertEqual(caught.exception.code, "forbidden_table")

        extra_manifest_field = self.dir / "extra-manifest-field.zip"
        _build_bundle(
            extra_manifest_field,
            {"records": [{"id": "1"}]},
            mutate_manifest=lambda manifest: manifest.__setitem__("credentials", []),
        )
        with self.assertRaises(BundleError) as caught:
            read_bundle(extra_manifest_field)
        self.assertEqual(caught.exception.code, "manifest_invalid")

        bad_table_path = self.dir / "bad-table-path.zip"
        _build_bundle(
            bad_table_path,
            {"records": [{"id": "1"}]},
            table_path_override={"records": "../records.jsonl"},
        )
        with self.assertRaises(BundleError) as caught:
            read_bundle(bad_table_path)
        self.assertEqual(caught.exception.code, "path_invalid")

    def test_invalid_rows_json_and_utf8_are_rejected(self) -> None:
        cases = [
            ("nan.zip", {"notes": b'{"x":NaN}\n'}, "invalid_json"),
            ("non-object.zip", {"notes": b"[1, 2]\n"}, "invalid_row"),
            ("bad-utf8.zip", {"notes": b"\xff\n"}, "invalid_json"),
            ("empty-line.zip", {"notes": b"\n"}, "invalid_json"),
            ("no-trailing-newline.zip", {"notes": b'{"x":1}'}, "invalid_table"),
            ("duplicate-key.zip", {"notes": b'{"x":1,"x":2}\n'}, "invalid_json"),
        ]
        for filename, raw_tables, expected_code in cases:
            with self.subTest(filename=filename):
                path = self.dir / filename
                _build_bundle(path, raw_tables=raw_tables, row_counts={k: 1 for k in raw_tables})
                with self.assertRaises(BundleError) as caught:
                    read_bundle(path)
                self.assertEqual(caught.exception.code, expected_code)

    def test_grants_and_tombstone_rows_are_opaque_and_safety_marked(self) -> None:
        snapshot = PortableSnapshot(
            format_version=1,
            exported_at=EXPORTED_AT,
            tables={
                "grants": [{"id": "grant-old", "active": True, "subject": "agent:B"}],
                "deletion_tombstones": [{"id": "deleted-1", "deleted_at": "2026-01-01T00:00:00Z"}],
            },
        )
        dest = self.dir / "grants.hearth.zip"
        write_bundle(snapshot, dest)
        loaded = read_bundle(dest)
        self.assertEqual(loaded.tables["grants"], snapshot.tables["grants"])
        self.assertEqual(loaded.tables["deletion_tombstones"], snapshot.tables["deletion_tombstones"])
        with zipfile.ZipFile(dest) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(manifest["safety"]["imported_grants_active"], False)
        self.assertEqual(manifest["safety"]["imported_content_confirmed"], False)
        self.assertEqual(manifest["safety"]["requires_fresh_owner_approval"], True)

    def test_reader_limits_reject_oversize_bundle(self) -> None:
        dest = self.dir / "normal.hearth.zip"
        write_bundle(_snapshot(), dest)
        with mock.patch("hearth.adapters.portable.MAX_UNCOMPRESSED_BYTES", 10):
            with self.assertRaises(BundleError) as caught:
                read_bundle(dest)
        self.assertEqual(caught.exception.code, "too_large")


if __name__ == "__main__":
    unittest.main()
