"""The descriptor entry points keep the rules of the path-based ones."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hearth.adapters import markdown, portable
from hearth.contracts import BundleError, MarkdownRecord, PortableSnapshot, ScanIssue

SNAPSHOT = PortableSnapshot(1, "2027-01-01T00:00:00Z", {"t": [{"a": "one"}], "u": []})


def bundle_error(call, *args) -> str:
    with pytest.raises(BundleError) as caught:
        call(*args)
    return caught.value.code


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    (tmp_path / "outside.md").write_text("OUTSIDE")
    (root / "a.md").write_text("# One\nText")
    (root / "sub" / "b.md").write_text("Content")
    (root / "bad.md").write_bytes(b"\xff")
    (root / "out.md").symlink_to(tmp_path / "outside.md")
    (root / "up.md").symlink_to("../outside.md")
    (root / "chain.md").symlink_to("out.md")
    (root / "in.md").symlink_to(root / "a.md")
    (root / "sub" / "in.md").symlink_to("../a.md")
    (root / "dir").symlink_to(root / "sub")
    (root / "gone.md").symlink_to(tmp_path / "missing")
    os.mkfifo(root / "pipe.md")
    return root


def test_scan_fd_equals_scan(tree: Path):
    expected = list(markdown.scan(tree))
    codes = {item.source_uri: item.code for item in expected if isinstance(item, ScanIssue)}
    assert codes == {
        "bad.md": "invalid_utf8",
        "chain.md": "symlink_escape",
        "dir": "symlink_rejected",
        "gone.md": "symlink_escape",
        "in.md": "symlink_rejected",
        "out.md": "symlink_escape",
        "pipe.md": "non_regular_file",
        "sub/in.md": "symlink_rejected",
        "up.md": "symlink_escape",
    }
    root = os.open(tree, os.O_RDONLY)
    for _ in range(2):  # the same descriptor can be scanned again
        os.listdir(root)  # moves the shared offset
        assert list(markdown.scan_fd(root)) == expected
    os.close(root)  # fails if the adapter had closed it


def test_scan_fd_stays_inside_when_directories_are_swapped(tree: Path, tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "b.md").write_text("OUTSIDE")
    root = os.open(tree, os.O_RDONLY)
    scan = markdown.scan_fd(root)
    assert isinstance(next(scan), MarkdownRecord)
    (tree / "sub").rename(tree / "moved")
    (tree / "sub").symlink_to(outside)
    rest = {item.source_uri: item for item in scan}
    assert isinstance(rest["sub/b.md"], ScanIssue)
    assert not [item for item in rest.values() if "OUTSIDE" in getattr(item, "body", "")]

    # The descriptor, not the name, decides what is scanned.
    tree.rename(tmp_path / "elsewhere")
    tree.symlink_to(outside)
    found = [item.body for item in markdown.scan_fd(root) if isinstance(item, MarkdownRecord)]
    assert found and "OUTSIDE" not in found
    os.close(root)


def test_scan_fd_refuses_anything_but_a_directory(tmp_path: Path):
    (tmp_path / "a.md").write_text("x")
    for path in (tmp_path / "a.md", Path("/dev/null")):
        fd = os.open(path, os.O_RDONLY)
        assert [getattr(item, "code", None) for item in markdown.scan_fd(fd)] == [
            "root_not_directory"
        ]
        os.close(fd)
    assert [getattr(item, "code", None) for item in markdown.scan_fd(fd)] == ["root_unavailable"]


@pytest.mark.parametrize("linked", ["root", "parent", "grandparent"])
def test_open_root_refuses_a_link_at_every_level(tmp_path: Path, linked: str):
    root = tmp_path / "grandparent" / "parent" / "root"
    root.mkdir(parents=True)
    os.close(markdown.open_root(root))
    target = {"root": root, "parent": root.parent, "grandparent": root.parent.parent}[linked]
    target.rename(tmp_path / "moved")
    target.symlink_to(tmp_path / "moved")
    assert root.is_dir()
    with pytest.raises(OSError):
        markdown.open_root(root)


def test_bundle_round_trip_over_descriptors(tmp_path: Path):
    portable.write_bundle(SNAPSHOT, tmp_path / "by-path.zip")
    fd = os.open(tmp_path / "by-fd.zip", os.O_RDWR | os.O_CREAT, 0o600)
    portable.write_bundle_fd(SNAPSHOT, fd)
    assert (tmp_path / "by-fd.zip").read_bytes() == (tmp_path / "by-path.zip").read_bytes()
    for _ in range(2):
        assert portable.read_bundle_fd(fd) == SNAPSHOT
    assert bundle_error(portable.write_bundle_fd, SNAPSHOT, fd) == "destination_not_empty"
    os.ftruncate(fd, 40)
    assert bundle_error(portable.read_bundle_fd, fd) == "invalid_archive"
    os.close(fd)


def test_bundle_descriptors_must_be_private_regular_files(tmp_path: Path):
    os.mkfifo(tmp_path / "pipe")
    for path, flags in ((tmp_path, os.O_RDONLY), (tmp_path / "pipe", os.O_RDWR), ("/dev/null", 2)):
        fd = os.open(path, flags)
        assert bundle_error(portable.read_bundle_fd, fd) == "not_a_file"
        assert bundle_error(portable.write_bundle_fd, SNAPSHOT, fd) == "not_a_file"
        os.close(fd)
    fd = os.open(tmp_path / "open.zip", os.O_RDWR | os.O_CREAT, 0o600)
    os.fchmod(fd, 0o644)
    assert bundle_error(portable.write_bundle_fd, SNAPSHOT, fd) == "destination_not_private"
    os.close(fd)
    fd = os.open(tmp_path / "ro.zip", os.O_RDONLY | os.O_CREAT, 0o600)
    assert bundle_error(portable.write_bundle_fd, SNAPSHOT, fd) == "write_failed"
    os.close(fd)


def test_staged_bundle_publishes_only_on_success(tmp_path: Path):
    target = tmp_path / "out.zip"
    with pytest.raises(RuntimeError):
        with portable.staged_bundle(target) as fd:
            os.write(fd, b"partial")
            assert os.fstat(fd).st_mode & 0o777 == 0o600
            raise RuntimeError
    assert list(tmp_path.iterdir()) == []

    with pytest.raises(BundleError) as caught:
        with portable.staged_bundle(target) as fd:
            target.write_text("appeared meanwhile")
    assert caught.value.code == "destination_exists"
    assert target.read_text() == "appeared meanwhile" and len(list(tmp_path.iterdir())) == 1


def test_open_root_passes_a_parent_it_cannot_list(tmp_path: Path):
    root = tmp_path / "closed" / "notes"
    root.mkdir(parents=True)
    (root / "a.md").write_text("text")
    root.parent.chmod(0o311)
    try:
        fd = markdown.open_root(root)
        assert os.listdir(fd) == ["a.md"]
        os.close(fd)
    finally:
        root.parent.chmod(0o700)
