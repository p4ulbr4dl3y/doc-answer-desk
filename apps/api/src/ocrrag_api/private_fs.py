"""Owner-only files and directories for data that must not be world-readable.

`open(path, "w")` creates a file as `0o666 & ~umask` - normally `0o644`, readable by every
local user. The keys file, its audit log and the job journals are user data, so this module
is the one place that decides their modes. The mode is applied to the temporary file
*before* `os.replace`: a rename keeps the source mode, and tightening the destination
afterwards would leave the new content briefly readable.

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
    return os.fdopen(fd, mode, encoding=None if "b" in mode else encoding)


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
