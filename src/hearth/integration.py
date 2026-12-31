"""Where the core uses the file adapters, on descriptors the owner passed in.

The core never opens a path a client sent. File access happens outside any
transaction, so a slow disk cannot hold up other callers.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from .adapters import markdown, portable
from .owner_service import OwnerService
from .transfer import ScanReport, SnapshotReport


def import_markdown(owner: OwnerService, root_label: str, root_fd: int) -> ScanReport:
    """Scan the folder the owner authorised. The authorisation is checked first."""
    authorized = owner.source_root_path(root_label)
    if not stat.S_ISDIR(os.fstat(root_fd).st_mode):
        owner.reject("invalid_request", "descriptor_not_directory")
    if markdown.descriptor_path(root_fd) != Path(authorized):
        # Moved, replaced, or never the approved folder.
        owner.reject("forbidden", "source_root_differs")
    records = list(markdown.scan_fd(root_fd))
    return owner.import_markdown(root_label=root_label, records=records)


def export_bundle(owner: OwnerService, fd: int) -> None:
    _require_file(owner, fd)
    portable.write_bundle_fd(owner.export_snapshot(), fd)


def import_bundle(owner: OwnerService, fd: int) -> SnapshotReport:
    _require_file(owner, fd)
    return owner.import_snapshot(portable.read_bundle_fd(fd))


def _require_file(owner: OwnerService, fd: int) -> None:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        owner.reject("invalid_request", "descriptor_not_regular_file")
