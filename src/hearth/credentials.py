"""Credential files. Tokens are never accepted as command-line arguments."""

from __future__ import annotations

import os
import stat
from pathlib import Path


class CredentialFileError(Exception):
    """The credential file is missing, unsafe or malformed."""


def write_credential(path: Path, token: str) -> None:
    """Fill a file made by ``reserve_credential``."""
    with open(path, "w", encoding="ascii") as handle:
        handle.write(token + "\n")


def reserve_credential(path: Path) -> None:
    """Create the private file first, so a token is never issued and then lost."""
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except OSError:
        raise CredentialFileError("cannot create the credential file; it must not exist") from None


def read_credential(path: Path) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, encoding="ascii") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise CredentialFileError("credential file must be a private regular file (0600)")
            token = handle.read(256).strip()
    except OSError as error:
        raise CredentialFileError(f"credential file cannot be read: {error.strerror}") from None
    except UnicodeError:
        raise CredentialFileError("credential file cannot be read: not ASCII") from None
    if not token:
        raise CredentialFileError("credential file is empty")
    return token
