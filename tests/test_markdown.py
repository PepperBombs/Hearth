from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401  (must run before hearth.adapters import)

from hearth.adapters.markdown import MAX_FILE_BYTES, scan
from hearth.adapters.markdown_parser import FrontMatterError, extract_links, extract_tags, parse_markdown
from hearth.contracts import MarkdownRecord, ScanIssue


FIXED_TS = 1767225600.125
FIXED_ISO = "2026-01-01T00:00:00.125000Z"


class MarkdownScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="hearth-md-test-")
        self.root = Path(self._tmp.name) / "root"
        self.root.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, relative: str, content: str | bytes, mtime: float = FIXED_TS) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            path.write_bytes(content.encode("utf-8"))
        else:
            path.write_bytes(content)
        os.utime(path, (mtime, mtime))
        return path

    def test_scan_parses_chinese_frontmatter_and_is_deterministic(self) -> None:
        note = (
            "---\n"
            'title: "番茄炒蛋"\n'
            "tags:\n"
            "  - 家常菜\n"
            "  - quick\n"
            "meta:\n"
            "  servings: 2\n"
            "  vegetarian: true\n"
            "---\n"
            "# 备用标题\n"
            "\n"
            "做法：先炒蛋。 #烹饪 [[蛋料理|鸡蛋]] [参考](https://example.invalid/eggs)\n"
            "\n"
            "```md\n"
            "# 代码里的标题不是标签\n"
            "```\n"
        )
        self._write("recipes/番茄.md", note)
        self._write(
            "plain.markdown",
            "# Plain Title\n\n正文 #inline [link](target.md)\n",
            mtime=FIXED_TS + 1,
        )
        self._write("ignored.txt", "# Not markdown\n")

        first = list(scan(self.root))
        second = list(scan(self.root))
        self.assertEqual(first, second)
        self.assertIsInstance(first[0], MarkdownRecord)
        self.assertIsInstance(first[1], MarkdownRecord)
        self.assertEqual([item.source_uri for item in first], ["plain.markdown", "recipes/番茄.md"])

        plain = first[0]
        assert isinstance(plain, MarkdownRecord)
        self.assertEqual(plain.title, "Plain Title")
        self.assertEqual(plain.modified_at, "2026-01-01T00:00:01.125000Z")
        self.assertEqual(plain.front_matter, {})
        self.assertEqual(plain.content_hash, hashlib.sha256(plain.body.encode("utf-8")).hexdigest())

        recipe = first[1]
        assert isinstance(recipe, MarkdownRecord)
        raw = note.encode("utf-8")
        self.assertEqual(recipe.content_hash, hashlib.sha256(raw).hexdigest())
        self.assertEqual(recipe.title, "番茄炒蛋")
        self.assertEqual(
            recipe.front_matter,
            {
                "title": "番茄炒蛋",
                "tags": ["家常菜", "quick"],
                "meta": {"servings": 2, "vegetarian": True},
            },
        )
        self.assertTrue(recipe.body.startswith("# 备用标题\n"))
        self.assertNotIn("title:", recipe.body)
        self.assertEqual(recipe.modified_at, FIXED_ISO)

        parsed = parse_markdown(note, fallback_title="fallback")
        self.assertEqual(parsed.tags, ("家常菜", "quick", "烹饪"))
        self.assertEqual(
            [(link.kind, link.text, link.target) for link in parsed.links],
            [
                ("wikilink", "鸡蛋", "蛋料理"),
                ("markdown", "参考", "https://example.invalid/eggs"),
            ],
        )
        plain_parsed = parse_markdown("# Plain Title\n\n正文 #inline [link](target.md)\n")
        self.assertEqual(plain_parsed.tags, ("inline",))
        self.assertIn(("markdown", "link", "target.md"), [(l.kind, l.text, l.target) for l in plain_parsed.links])

    def test_scan_reports_bad_files_and_continues(self) -> None:
        self._write("good.md", "# 好文件\n\n内容 #标签\n")
        self._write("bad-utf8.md", b"\xff\xfe\x00broken")
        self._write("bad-frontmatter.md", "---\ntitle: [unterminated\n---\nbody\n")

        results = list(scan(self.root))
        records = [item for item in results if isinstance(item, MarkdownRecord)]
        issues = [item for item in results if isinstance(item, ScanIssue)]
        self.assertEqual([record.source_uri for record in records], ["good.md"])
        self.assertEqual(records[0].title, "好文件")
        self.assertEqual(
            [(issue.source_uri, issue.code) for issue in issues],
            [("bad-frontmatter.md", "invalid_front_matter"), ("bad-utf8.md", "invalid_utf8")],
        )

    def test_scan_rejects_non_regular_files_and_oversize(self) -> None:
        self._write("normal.md", "# Normal\n")
        os.mkfifo(self.root / "fifo.md")
        self._write("big.md", "x" * 80)
        with mock.patch("hearth.adapters.markdown.MAX_FILE_BYTES", 64):
            results = list(scan(self.root))
        issues = [item for item in results if isinstance(item, ScanIssue)]
        records = [item for item in results if isinstance(item, MarkdownRecord)]
        self.assertEqual([record.source_uri for record in records], ["normal.md"])
        self.assertEqual(
            [(issue.source_uri, issue.code) for issue in issues],
            [("big.md", "file_too_large"), ("fifo.md", "non_regular_file")],
        )
        self.assertGreaterEqual(MAX_FILE_BYTES, 64)

    def test_scan_rejects_symlink_escapes_and_inside_symlinks(self) -> None:
        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        secret = outside / "secret.md"
        secret.write_text("# Secret\n", encoding="utf-8")
        self._write("real.md", "# Real\n")
        os.symlink(secret, self.root / "escape.md")
        os.symlink(outside, self.root / "escape-dir")
        os.symlink(self.root / "real.md", self.root / "inside.md")

        results = list(scan(self.root))
        records = [item for item in results if isinstance(item, MarkdownRecord)]
        issues = [item for item in results if isinstance(item, ScanIssue)]
        self.assertEqual([record.source_uri for record in records], ["real.md"])
        self.assertEqual(
            [(issue.source_uri, issue.code) for issue in issues],
            [
                ("escape-dir", "symlink_escape"),
                ("escape.md", "symlink_escape"),
                ("inside.md", "symlink_rejected"),
            ],
        )
        self.assertNotIn("secret", " ".join(record.body for record in records))

    def test_scan_normalizes_root_with_dotdot_and_never_scans_siblings(self) -> None:
        self._write("root-note.md", "# Root note\n")
        sibling = Path(self._tmp.name) / "sibling"
        sibling.mkdir()
        (sibling / "outside.md").write_text("# Outside\n", encoding="utf-8")
        twisted_root = self.root / ".." / "root"
        results = list(scan(twisted_root))
        self.assertEqual(
            [item.source_uri for item in results if isinstance(item, MarkdownRecord)],
            ["root-note.md"],
        )

    def test_scan_invalid_root_yields_issue(self) -> None:
        missing = Path(self._tmp.name) / "missing"
        results = list(scan(missing))
        self.assertEqual(len(results), 1)
        assert isinstance(results[0], ScanIssue)
        self.assertEqual(results[0].code, "root_unavailable")

        file_root = self._write("file.md", "# File\n")
        results = list(scan(file_root))
        self.assertEqual(len(results), 1)
        assert isinstance(results[0], ScanIssue)
        self.assertEqual(results[0].code, "root_not_directory")


class MarkdownParserTests(unittest.TestCase):
    def test_frontmatter_subset_features(self) -> None:
        text = (
            "\ufeff---\r\n"
            "title: 'It''s a note'\r\n"
            "count: 4\r\n"
            "ratio: 0.5\r\n"
            "enabled: false\r\n"
            "missing: null\r\n"
            "inline: [a, \"b,c\", 2]\r\n"
            "nested: {x: 1, y: two}\r\n"
            "body: |\r\n"
            "  line one\r\n"
            "  line two\r\n"
            "---\r\n"
            "# Heading\r\n"
            "Text with `#notatag` and #real-tag.\r\n"
        )
        parsed = parse_markdown(text)
        self.assertEqual(parsed.title, "It's a note")
        self.assertEqual(parsed.front_matter["count"], 4)
        self.assertEqual(parsed.front_matter["ratio"], 0.5)
        self.assertIs(parsed.front_matter["enabled"], False)
        self.assertIsNone(parsed.front_matter["missing"])
        self.assertEqual(parsed.front_matter["inline"], ["a", "b,c", 2])
        self.assertEqual(parsed.front_matter["nested"], {"x": 1, "y": "two"})
        self.assertIn("line one\nline two", parsed.front_matter["body"])
        self.assertEqual(parsed.tags, ("real-tag",))
        self.assertEqual(extract_tags("", {"tags": "#a, b c"}), ("a", "b", "c"))

    def test_links_ignore_code_and_dedupe_order(self) -> None:
        body = (
            "[a](one.md) `[skip](no.md)`\n"
            "```\n[skip2](no2.md) [[skip]]\n```\n"
            "![img](pic.png) [[Wiki Page]] [[Target|Label]]\n"
        )
        links = extract_links(body)
        self.assertEqual(
            [(link.kind, link.text, link.target) for link in links],
            [
                ("markdown", "a", "one.md"),
                ("image", "img", "pic.png"),
                ("wikilink", "Wiki Page", "Wiki Page"),
                ("wikilink", "Label", "Target"),
            ],
        )

    def test_malformed_frontmatter_rejected(self) -> None:
        for text in (
            "---\ntitle: [broken\n---\nbody\n",
            "---\nkey: &anchor value\n---\nbody\n",
            "---\na: 1\na: 2\n---\nbody\n",
            "---\ntitle: \"unterminated\n---\nbody\n",
        ):
            with self.assertRaises(FrontMatterError):
                parse_markdown(text)

    def test_no_frontmatter_and_fallback_title(self) -> None:
        parsed = parse_markdown("Just body\n", fallback_title="stem")
        self.assertEqual(parsed.title, "stem")
        self.assertEqual(parsed.body, "Just body\n")
        self.assertEqual(parsed.front_matter, {})


if __name__ == "__main__":
    unittest.main()
