"""Shared contract between the core and the file adapters.

The core owns the database. Adapters only turn files into these values and back;
they never open the database, check permissions or decide what is trusted.

Adapter functions, implemented outside the core:

``hearth.adapters.markdown.scan(root: Path) -> Iterator[MarkdownRecord | ScanIssue]``
    Read-only, deterministic order, UTF-8. Never follows a symlink out of
    ``root``. A bad file yields a ``ScanIssue`` and does not stop the scan.

``hearth.adapters.portable.write_bundle(snapshot: PortableSnapshot, destination: Path) -> None``
    Atomic, file mode 0600, refuses to overwrite, and includes per-table counts
    and sha256 checksums.

``hearth.adapters.portable.read_bundle(source: Path) -> PortableSnapshot``
    Validates version, checksums, sizes and paths. Raises ``BundleError`` and
    returns nothing partial.

The core receives open descriptors instead of paths and uses these entry points.
They follow the same rules and never close the descriptor:

``hearth.adapters.markdown.scan_fd(root_fd: int) -> Iterator[MarkdownRecord | ScanIssue]``
``hearth.adapters.portable.write_bundle_fd(snapshot: PortableSnapshot, fd: int) -> None``
``hearth.adapters.portable.read_bundle_fd(fd: int) -> PortableSnapshot``
"""

from __future__ import annotations

from dataclasses import dataclass

SNAPSHOT_FORMAT_VERSION = 1


@dataclass(frozen=True)
class MarkdownRecord:
    """One Markdown file. Everything in it is untrusted input."""

    source_uri: str  # POSIX path relative to the root, stable identity
    content_hash: str  # sha256 hex of the raw bytes
    title: str
    body: str  # without front matter
    front_matter: dict[str, object]  # untrusted data, never a grant or a confirmation
    modified_at: str  # UTC ISO 8601


@dataclass(frozen=True)
class ScanIssue:
    """A file that could not be read; the scan continues after it."""

    source_uri: str
    code: str
    message: str


@dataclass(frozen=True)
class PortableSnapshot:
    """A credential-free copy of the stored data. The core defines row schemas."""

    format_version: int  # starts at 1
    exported_at: str  # UTC ISO 8601
    tables: dict[str, list[dict[str, object]]]  # JSON-safe rows


class BundleError(Exception):
    """Raised by ``read_bundle`` when a bundle cannot be fully validated."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
