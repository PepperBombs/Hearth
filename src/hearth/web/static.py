"""The front end's files, read once at the start.

Requests are only looked up in this table, so no request can name a path.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}
MAX_TOTAL = 32 * 1024 * 1024

Files = dict[str, tuple[str, bytes]]


def load(root: Path) -> Files:
    """Regular files of known types. Links and dot files are left out."""
    files: Files = {}
    total = 0
    for directory, names, entries in os.walk(root):
        names[:] = [name for name in names if not name.startswith(".")]
        for name in entries:
            path = Path(directory) / name
            kind = TYPES.get(path.suffix)
            if name.startswith(".") or kind is None or not stat.S_ISREG(path.lstat().st_mode):
                continue
            data = path.read_bytes()
            total += len(data)
            if total > MAX_TOTAL:
                raise OSError(f"{root} holds more than {MAX_TOTAL} bytes")
            files["/" + path.relative_to(root).as_posix()] = (kind, data)
    if "/index.html" not in files:
        raise OSError(f"{root} has no index.html")
    files["/"] = files["/index.html"]
    return files
