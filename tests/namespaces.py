"""Can this host separate users without privileges? Standard library only.

It asks the host and not ``isolation``, so a defect there fails the tests
instead of skipping them.
"""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
from pathlib import Path


def lacking() -> str:
    """What the host lacks, or an empty string."""
    missing = [name for name in ("newuidmap", "newgidmap") if shutil.which(name) is None]
    user = {str(os.getuid()), pwd.getpwuid(os.getuid()).pw_name}
    for path, count in (("/etc/subuid", 8), ("/etc/subgid", 10)):
        try:
            ranges = [line.split(":") for line in Path(path).read_text().splitlines()]
        except OSError:
            ranges = []
        if not any(row[0] in user and int(row[2]) >= count for row in ranges if len(row) == 3):
            missing.append(f"a range in {path}")
    # Existing tools and settings are not enough: the host may still refuse.
    attempt = ["/usr/bin/unshare", "--user", "--pid", "--fork", "/usr/bin/true"]
    try:
        works = subprocess.run(attempt, capture_output=True, check=False).returncode == 0
    except OSError:
        works = False
    if not works:
        missing.append("unprivileged user and pid namespaces")
    return ", ".join(missing)
