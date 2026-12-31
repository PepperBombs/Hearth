"""Where the core calls the file adapters.

They are loaded on use, so a build without them still runs the core and fails
those commands with ``AdapterNotImplementedError``.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path
from types import ModuleType

from .errors import HearthError
from .owner_service import OwnerService
from .transfer import ScanReport, SnapshotReport


class AdapterNotImplementedError(NotImplementedError):
    """The requested file adapter is not part of this build."""


def _adapter(name: str) -> ModuleType:
    module = f"hearth.adapters.{name}"
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as error:
        # A missing third-party dependency inside an adapter is a real fault.
        if error.name not in ("hearth.adapters", module):
            raise
        raise AdapterNotImplementedError(f"{module} is not implemented in this build") from None


def import_markdown(owner: OwnerService, root_label: str) -> ScanReport:
    """Scan a folder the owner authorised. The authorisation is checked first."""
    root = Path(owner.source_root_path(root_label))
    if os.path.realpath(root) != str(root):
        # Replaced by a link. This gives a clear refusal; the scan itself opens
        # the path without following links, so a later swap is refused as well.
        raise HearthError("forbidden")
    records = _adapter("markdown").scan(root, canonical=True)
    return owner.import_markdown(root_label=root_label, records=records)


def export_bundle(owner: OwnerService, destination: Path) -> None:
    adapter = _adapter("portable")
    adapter.write_bundle(owner.export_snapshot(), destination)


def import_bundle(owner: OwnerService, source: Path) -> SnapshotReport:
    return owner.import_snapshot(_adapter("portable").read_bundle(source))
