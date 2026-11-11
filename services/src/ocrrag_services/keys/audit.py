"""Reading the append-only key audit log without loading the whole file.

The log grows with use and no route truncates it (ADR-0041), so reading it must not grow
with it: only the tail that can hold the requested events is read. A line cut by the seek
is dropped instead of being half-parsed into a broken event.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final, TypeVar

from pydantic import BaseModel

# Fifty events fit in a fraction of this; the floor keeps a burst of long lines readable.
AUDIT_TAIL_BYTES: Final[int] = 64 * 1024
MIN_LINE_BYTES: Final[int] = 512


ModelT = TypeVar("ModelT", bound=BaseModel)


def read_audit_tail(path: Path, model: type[ModelT], limit: int) -> tuple[ModelT, ...]:
    """The newest `limit` events, newest first, read from the end of the file.

    `limit` counts events, not bytes: the window is sized from it, and a leading partial
    line is discarded. An unreadable file is an empty log, as it was before.
    """
    if not path.exists():
        return ()
    window = max(AUDIT_TAIL_BYTES, limit * MIN_LINE_BYTES)
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            start = max(0, size - window)
            handle.seek(start)
            data = handle.read()
    except OSError:
        return ()
    lines = data.decode("utf-8", "replace").splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    events: list[ModelT] = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            events.append(model.model_validate_json(line))
        except ValueError:
            continue
        if len(events) >= limit:
            break
    return tuple(events)


__all__ = ["AUDIT_TAIL_BYTES", "MIN_LINE_BYTES", "read_audit_tail"]
