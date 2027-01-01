"""Regressions for defects found while integrating the file adapters."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from hearth import contracts
from hearth.adapters import markdown, portable
from hearth.adapters.markdown_parser import parse_document
from hearth.contracts import MarkdownRecord, PortableSnapshot, ScanIssue
from tests.conftest import error_code


def summary(items) -> dict[str, str]:
    return {
        item.source_uri: item.code if isinstance(item, ScanIssue) else item.body for item in items
    }


def test_directory_swapped_for_symlink_during_scan_stays_inside(tmp_path: Path):
    outside, root = tmp_path / "outside", tmp_path / "root"
    outside.mkdir()
    (outside / "x.md").write_text("OUTSIDE")
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "x.md").write_text("inside")
    (root / "a.md").write_text("first")
    scan = markdown.scan(root)
    assert isinstance(next(scan), MarkdownRecord)
    (root / "sub").rename(root / "moved")
    (root / "sub").symlink_to(outside)
    assert summary(scan) == {"sub/x.md": "symlink_rejected"}


@pytest.mark.parametrize(
    "bad",
    ["---\na: " + "[" * 3000 + "]" * 3000 + "\n---\nx", "---\na: " + "x" * 20_000 + "\n---\nx"],
    ids=["nested", "oversized"],
)
def test_hostile_front_matter_does_not_stop_the_scan(tmp_path: Path, bad: str):
    (tmp_path / "a.md").write_text(bad)
    (tmp_path / "b.md").write_text("fine")
    assert summary(markdown.scan(tmp_path)) == {"a.md": "invalid_front_matter", "b.md": "fine"}


def test_very_deep_directories_are_reported(tmp_path: Path):
    deep = tmp_path.joinpath(*["d"] * (markdown.MAX_DEPTH + 1))
    deep.mkdir(parents=True)
    (deep / "x.md").write_text("too deep")
    (tmp_path / "z.md").write_text("fine")
    found = summary(markdown.scan(tmp_path))
    assert found == {"/".join(["d"] * (markdown.MAX_DEPTH + 1)): "too_deep", "z.md": "fine"}


def test_link_extraction_is_not_part_of_a_scan(tmp_path: Path, monkeypatch):
    def fail(*_args):
        raise AssertionError("quadratic on hostile input")

    monkeypatch.setattr("hearth.adapters.markdown_parser.extract_links", fail)
    (tmp_path / "a.md").write_text("[[[[")
    assert summary(markdown.scan(tmp_path)) == {"a.md": "[[[["}


def test_reading_a_fifo_as_bundle_does_not_block(tmp_path: Path):
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(contracts.BundleError) as caught:
        portable.read_bundle(tmp_path / "pipe")
    assert caught.value.code == "not_a_file"


def test_overly_nested_row_is_a_bundle_error(tmp_path: Path):
    value: list = []
    for _ in range(5000):
        value = [value]
    snapshot = PortableSnapshot(1, "2027-01-01T00:00:00Z", {"t": [{"a": value}]})
    with pytest.raises(contracts.BundleError):
        portable.write_bundle(snapshot, tmp_path / "x.zip")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("part", ["root", "parent"])
def test_canonical_root_is_opened_without_following_links(tmp_path: Path, part: str):
    root = tmp_path / "parent" / "root"
    root.mkdir(parents=True)
    (root / "a.md").write_text("approved")
    assert summary(markdown.scan(root, canonical=True)) == {"a.md": "approved"}
    target = root if part == "root" else root.parent
    target.rename(tmp_path / "moved")
    target.symlink_to(tmp_path / "moved")
    assert summary(markdown.scan(root, canonical=True)) == {".": "root_unavailable"}


def test_only_the_authorized_root_is_scanned(world, tmp_path: Path):
    """The core compares where the descriptor is now with what the owner approved."""
    from hearth import integration

    notes, other = tmp_path / "notes", tmp_path / "other"
    notes.mkdir()
    other.mkdir()
    (other / "x.md").write_text("never approved")
    world.owner.authorize_source_root(root_label="notes", path=str(notes), scope="project:hearth")
    before = len(world.owner.search_memories())

    approved, wrong = (os.open(path, os.O_RDONLY) for path in (notes, other))
    notes.rmdir()
    notes.symlink_to(other)
    for descriptor in (approved, wrong):
        assert error_code(integration.import_markdown, world.owner, "notes", descriptor) == (
            "forbidden"
        )
        assert world.last_audit()["reason"] == "source_root_differs"
        os.close(descriptor)  # still open: the core side never closes the caller's copy
    assert len(world.owner.search_memories()) == before


def test_heading_parsing_is_linear():
    started = time.monotonic()
    for filler in (" ", "\t", "#", " #"):
        parse_document("# a" + filler * 200_000 + "x")
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    ("line", "title"),
    [("# One", "One"), ("## Two ##  ", "Two"), ("# C# notes", "C# notes"), ("#tag", "fallback")],
)
def test_heading_titles(line: str, title: str):
    assert parse_document(line, fallback_title="fallback")[0] == title
