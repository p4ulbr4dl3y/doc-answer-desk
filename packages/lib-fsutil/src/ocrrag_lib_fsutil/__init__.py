"""Owner-only files and directories for data that must not be world-readable.

Anything this project writes that a local attacker must not read: uploaded documents,
cached pages, session journals, the keys file and its audit log, job journals. This
module is the one place that decides their modes. The mode is applied to the temporary
file *before* `os.replace`: a rename keeps the source mode, and tightening the
destination afterwards would leave the new content briefly readable.

`os.chmod` is best-effort. Windows only models the read-only bit, and an unsupported mode
must never break an import or a write on a platform where it cannot be enforced.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from pathlib import Path
from typing import IO, Any, Final, Literal

FILE_MODE: Final[int] = 0o600
DIR_MODE: Final[int] = 0o700
WriteMode = Literal["w", "a", "wb", "ab"]


def modes_enforced() -> bool:
    """Whether POSIX permission bits mean anything on this platform.

    Windows models only the read-only bit: `os.stat` reports every file 0666 and every
    directory 0777, and access is decided by ACLs instead. A check that reads group/other
    bits there sees a shared directory where there is none, and a test that expects 0600
    asserts a property the platform cannot hold.
    """
    return os.name != "nt"


def _chmod(path: Path, mode: int) -> None:
    with contextlib.suppress(OSError, NotImplementedError):
        # Windows has no POSIX mode; the write itself is what must not fail.
        os.chmod(path, mode)


def ensure_private_dir(path: Path) -> None:
    """Create `path` (and missing parents) and keep the directory itself owner-only."""
    path.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
    _chmod(path, DIR_MODE)


def ensure_private_file(path: Path) -> None:
    """Tighten an existing file to 0600; used after opening a file for append."""
    _chmod(path, FILE_MODE)


def open_private_fd(path: Path, flags: int) -> int:
    """`os.open` that leaves the file at 0600 even when it already existed as 0644."""
    fd = os.open(path, flags, FILE_MODE)
    _chmod(path, FILE_MODE)
    return fd


def open_private(
    path: Path, mode: WriteMode = "w", *, encoding: str = "utf-8", exclusive: bool = False
) -> IO[Any]:
    """Open for writing with the mode applied before the caller can write any data."""
    flags = os.O_WRONLY | os.O_CREAT
    flags |= os.O_APPEND if "a" in mode else os.O_TRUNC
    if exclusive:
        flags |= os.O_EXCL
    fd = open_private_fd(path, flags)
    if "b" in mode:
        return os.fdopen(fd, mode)
    # `newline=""`: the bytes are the text, on every platform. Windows text mode wrote
    # "\r\n", so a published ruling hashed differently from the upload that indexed it,
    # and after a restart its `document_id` changed under the ticket that linked to it.
    return os.fdopen(fd, mode, encoding=encoding, newline="")


def write_private_text(target: Path, text: str) -> None:
    """Replace `target` atomically with `text`; the temp file is 0600 before the rename."""
    temporary = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open_private(temporary, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


__all__ = [
    "DIR_MODE",
    "FILE_MODE",
    "WriteMode",
    "ensure_private_dir",
    "ensure_private_file",
    "modes_enforced",
    "open_private",
    "open_private_fd",
    "write_private_text",
]
