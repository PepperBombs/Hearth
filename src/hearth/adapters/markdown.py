"""Read-only Markdown source adapter.

The core authorizes a root directory; this adapter guarantees that scanning
stays inside that root, never follows symlinks, reports bad files as
``ScanIssue`` values, and yields a deterministic order.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from hearth.contracts import MarkdownRecord, ScanIssue

from .markdown_parser import (
    FrontMatterError,
    MarkdownLink,
    ParsedMarkdown,
    extract_links,
    extract_tags,
    parse_document,
    parse_markdown,
)

MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
MAX_FILE_BYTES = 1_048_576
MAX_FILES = 10_000
MAX_DEPTH = 64

_SYMLINK_MESSAGE = "symbolic links are not followed during scan"
_FILE_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_DIRECTORY

__all__ = [
    "MARKDOWN_SUFFIXES",
    "MAX_DEPTH",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MarkdownLink",
    "ParsedMarkdown",
    "extract_links",
    "extract_tags",
    "open_root",
    "parse_markdown",
    "scan",
    "scan_fd",
]


@dataclass(frozen=True)
class _FoundFile:
    source_uri: str


@dataclass(frozen=True)
class _FoundIssue:
    source_uri: str
    code: str
    message: str


def scan(root: Path, *, canonical: bool = False) -> Iterator[MarkdownRecord | ScanIssue]:
    """Scan ``root`` for Markdown files and yield records or per-file issues.

    The root itself is resolved once because the trusted caller selected it.
    Descendants are never followed through symlinks.  Any symlink, non-regular
    Markdown entry, oversized file, invalid UTF-8 document or malformed front
    matter is reported as a ``ScanIssue`` without stopping the scan.

    With ``canonical`` the root must already be a fully resolved path: it is
    opened without following a link in any component, so the folder that is
    scanned is the one that was authorized, even if a link replaces it now.
    """

    root_path = Path(root)
    if "\x00" in str(root_path):
        yield ScanIssue(source_uri=".", code="invalid_root", message="root path contains a NUL byte")
        return

    try:
        root_stat = os.stat(root_path)
    except OSError as exc:
        yield ScanIssue(source_uri=".", code="root_unavailable", message=_safe_message(exc))
        return
    if not stat.S_ISDIR(root_stat.st_mode):
        yield ScanIssue(source_uri=".", code="root_not_directory", message="root is not a directory")
        return

    try:
        root_real = root_path if canonical else Path(os.path.realpath(root_path))
    except OSError as exc:
        yield ScanIssue(source_uri=".", code="root_unavailable", message=_safe_message(exc))
        return

    try:
        root_fd = open_root(root_real)
    except OSError as exc:
        yield ScanIssue(source_uri=".", code="root_unavailable", message=_safe_message(exc))
        return
    try:
        yield from _scan_root(root_fd, root_real)
    finally:
        os.close(root_fd)


def scan_fd(root_fd: int) -> Iterator[MarkdownRecord | ScanIssue]:
    """Scan the directory behind ``root_fd`` under the same rules as ``scan``.

    The caller opened and authorized the directory and keeps the descriptor:
    it is not closed here. Its path is only used to label rejected symlinks.
    """

    try:
        root_stat = os.fstat(root_fd)
        if not stat.S_ISDIR(root_stat.st_mode):
            yield ScanIssue(".", "root_not_directory", "root is not a directory")
            return
        os.lseek(root_fd, 0, os.SEEK_SET)  # the offset is shared with the sender
    except OSError as exc:
        yield ScanIssue(source_uri=".", code="root_unavailable", message=_safe_message(exc))
        return
    yield from _scan_root(root_fd, descriptor_path(root_fd))


def descriptor_path(fd: int) -> Path | None:
    """Where an open directory is now, according to the kernel (Linux only)."""
    try:
        path = Path(os.readlink(f"/proc/self/fd/{fd}"))
    except OSError:
        return None
    return path if path.is_absolute() else None


def _scan_root(root_fd: int, root_real: Path | None) -> Iterator[MarkdownRecord | ScanIssue]:
    """Walk and read relative to open directory descriptors.

    Paths are never reopened by name from the top, so replacing a directory
    with a symlink during the scan cannot lead outside the root.
    """

    files: list[_FoundFile] = []
    issues: list[_FoundIssue] = []
    file_count = 0
    aborted = False

    def collect(directory_fd: int, prefix: str, depth: int) -> None:
        nonlocal file_count, aborted
        try:
            with os.scandir(directory_fd) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError as exc:
            source_uri = prefix or "."
            issues.append(_FoundIssue(source_uri, "directory_unreadable", _safe_message(exc)))
            return

        for entry in entries:
            if aborted:
                return
            source_uri = f"{prefix}/{entry.name}" if prefix else entry.name
            try:
                entry_stat = entry.stat(follow_symlinks=False)
            except OSError as exc:
                issues.append(_FoundIssue(source_uri, "stat_failed", _safe_message(exc)))
                continue

            if stat.S_ISLNK(entry_stat.st_mode):
                escapes = _escapes_root(entry.name, directory_fd, prefix, root_real)
                code = "symlink_escape" if escapes else "symlink_rejected"
                issues.append(_FoundIssue(source_uri, code, _SYMLINK_MESSAGE))
                continue
            if stat.S_ISDIR(entry_stat.st_mode):
                if depth >= MAX_DEPTH:
                    issues.append(
                        _FoundIssue(source_uri, "too_deep", f"directory depth exceeds {MAX_DEPTH}")
                    )
                    continue
                try:
                    child_fd = os.open(entry.name, _DIRECTORY_FLAGS, dir_fd=directory_fd)
                except OSError as exc:
                    issues.append(_FoundIssue(source_uri, *_open_failure(exc)))
                    continue
                try:
                    collect(child_fd, source_uri, depth + 1)
                finally:
                    os.close(child_fd)
                continue
            suffix = Path(entry.name).suffix.lower()
            if stat.S_ISREG(entry_stat.st_mode):
                if suffix not in MARKDOWN_SUFFIXES:
                    continue
                file_count += 1
                if file_count > MAX_FILES:
                    issues.append(
                        _FoundIssue(source_uri, "too_many_files", f"scan exceeded {MAX_FILES} files")
                    )
                    aborted = True
                    return
                files.append(_FoundFile(source_uri=source_uri))
                continue
            if suffix in MARKDOWN_SUFFIXES:
                issues.append(
                    _FoundIssue(source_uri, "non_regular_file", "Markdown path is not a regular file")
                )

    collect(root_fd, "", 0)

    # Deterministic output: sorted by relative POSIX path, issues before any
    # record sharing the same path (for example a rejected symlink named a.md).
    combined: list[tuple[str, int, object]] = []
    for found in files:
        combined.append((found.source_uri, 1, found))
    for found_issue in issues:
        combined.append((found_issue.source_uri, 0, found_issue))
    combined.sort(key=lambda item: (item[0], item[1], _issue_sort_key(item[2])))

    for source_uri, kind, item in combined:
        if kind == 0:
            issue = item
            assert isinstance(issue, _FoundIssue)
            yield ScanIssue(source_uri=issue.source_uri, code=issue.code, message=issue.message)
        else:
            assert isinstance(item, _FoundFile)
            yield _read_markdown(item, root_fd)


def _issue_sort_key(item: object) -> tuple[str, str]:
    if isinstance(item, _FoundIssue):
        return (item.code, item.message)
    return ("", "")


def _escapes_root(name: str, directory_fd: int, prefix: str, root_real: Path | None) -> bool:
    """Label a rejected link. Unknown counts as escaping; neither is followed."""
    if root_real is None:
        return True
    try:
        target = os.readlink(name, dir_fd=directory_fd)
        resolved = Path(os.path.realpath(os.path.join(root_real, prefix, target)))
    except OSError:
        return True
    return not _is_relative_to(resolved, root_real)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _safe_message(exc: BaseException) -> str:
    if isinstance(exc, OSError):
        name = exc.strerror or type(exc).__name__
        return f"{name} (errno {exc.errno})" if exc.errno is not None else name
    return type(exc).__name__


def _open_failure(exc: OSError) -> tuple[str, str]:
    # O_DIRECTORY reports a symlink as ENOTDIR on Linux.
    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
        return "symlink_rejected", _SYMLINK_MESSAGE
    return "read_failed", _safe_message(exc)


def open_root(path: Path) -> int:
    """Open an absolute directory from ``/``, refusing a link at every step.

    The directories above it only need to be searchable, as with any path.
    """
    if not path.is_absolute() or ".." in path.parts:
        raise OSError(errno.EINVAL, "root path is not canonical")
    passing = _DIRECTORY_FLAGS | getattr(os, "O_PATH", 0)
    parts = path.parts[1:]
    directory_fd = os.open("/", passing if parts else _DIRECTORY_FLAGS)
    for position, part in enumerate(parts, 1):
        flags = passing if position < len(parts) else _DIRECTORY_FLAGS
        try:
            child_fd = os.open(part, flags, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
        directory_fd = child_fd
    return directory_fd


def _open_beneath(root_fd: int, source_uri: str) -> int:
    """Open a file one component at a time, refusing a symlink at every step."""
    *parents, name = source_uri.split("/")
    directory_fd = os.dup(root_fd)
    try:
        for part in parents:
            child_fd = os.open(part, _DIRECTORY_FLAGS, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child_fd
        return os.open(name, _FILE_FLAGS, dir_fd=directory_fd)
    finally:
        os.close(directory_fd)


def _read_markdown(found: _FoundFile, root_fd: int) -> MarkdownRecord | ScanIssue:
    try:
        fd = _open_beneath(root_fd, found.source_uri)
    except OSError as exc:
        return ScanIssue(found.source_uri, *_open_failure(exc))
    try:
        try:
            open_stat = os.fstat(fd)
        except OSError as exc:
            return ScanIssue(found.source_uri, "stat_failed", _safe_message(exc))
        if not stat.S_ISREG(open_stat.st_mode):
            return ScanIssue(
                found.source_uri,
                "non_regular_file",
                "Markdown path is not a regular file",
            )
        if open_stat.st_size > MAX_FILE_BYTES:
            return ScanIssue(
                found.source_uri,
                "file_too_large",
                f"file exceeds {MAX_FILE_BYTES} bytes",
            )
        chunks: list[bytes] = []
        remaining = MAX_FILE_BYTES + 1
        while remaining > 0:
            try:
                chunk = os.read(fd, min(65_536, remaining))
            except OSError as exc:
                return ScanIssue(found.source_uri, "read_failed", _safe_message(exc))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > MAX_FILE_BYTES:
            return ScanIssue(
                found.source_uri,
                "file_too_large",
                f"file exceeds {MAX_FILE_BYTES} bytes",
            )
        modified_at = _utc_timestamp(open_stat.st_mtime)
    finally:
        os.close(fd)

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return ScanIssue(
            found.source_uri,
            "invalid_utf8",
            "file is not valid UTF-8",
        )

    fallback_title = Path(found.source_uri).stem or found.source_uri
    try:
        title, body, front_matter = parse_document(text, fallback_title=fallback_title)
    except FrontMatterError as exc:
        return ScanIssue(
            found.source_uri,
            "invalid_front_matter",
            str(exc),
        )

    return MarkdownRecord(
        source_uri=found.source_uri,
        content_hash=hashlib.sha256(data).hexdigest(),
        title=title,
        body=body,
        front_matter=front_matter,
        modified_at=modified_at,
    )


def _utc_timestamp(timestamp: float) -> str:
    return (
        datetime.fromtimestamp(timestamp, tz=timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )
