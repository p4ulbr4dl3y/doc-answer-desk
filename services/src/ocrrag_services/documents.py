"""Paths chosen by an operator -> `RawDoc`, without importing a connector plugin.

Discovery of a connector's own corpus belongs to the connector. This module is the
adapter for explicit files and directories on a command line, so it stays independent
of any plugin package and keeps the supported suffixes in one place.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

import anyio
from ocrrag_core import ConfigError, PermanentError, RawDoc, UnsupportedFormat

from .policy import MAX_INGEST_ITEMS
from .principal import Forbidden, Principal

MEDIA_TYPES: Mapping[str, str] = MappingProxyType(
    {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
        ".bmp": "image/bmp",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".csv": "text/csv",
        ".md": "text/markdown",
        ".txt": "text/plain",
    }
)


def media_type_for(path: Path) -> str:
    """Map a suffix to the media type handed to OCR; unknown suffixes are a hard error."""
    suffix = path.suffix.lower()
    try:
        return MEDIA_TYPES[suffix]
    except KeyError as exc:
        raise UnsupportedFormat(f"unsupported file type {suffix or path.name!r}") from exc


def authorize_paths(principal: Principal, paths: Sequence[str]) -> None:
    """Only the local operator may name files on the host: a token could read them."""
    if paths and principal.kind != "local":
        raise Forbidden("paths are available only to the local principal")


def expand_paths(paths: Sequence[Path]) -> tuple[Path, ...]:
    """Files and directories -> sorted, deduplicated files; hidden parts skipped in walks."""
    found: dict[Path, Path] = {}
    for raw in paths:
        path = raw.expanduser()
        if path.is_file():
            candidates: tuple[Path, ...] = (path,)
        elif path.is_dir():
            candidates = _walk(path)
        else:
            raise PermanentError(f"no such file or directory: {raw}")
        for candidate in candidates:
            media_type_for(candidate)
            found.setdefault(candidate.resolve(), candidate)
    if not found:
        raise ConfigError("no supported files found")
    # A directory expands to many files: the bound belongs to what will be ingested, not
    # to how many arguments the caller typed (ADR-0025).
    if len(found) > MAX_INGEST_ITEMS:
        raise ConfigError(f"at most {MAX_INGEST_ITEMS} paths per ingest")
    return tuple(found.values())


async def read_raw(path: Path) -> RawDoc:
    """Read one file off the event loop; the hash is computed from the same bytes."""
    return await anyio.to_thread.run_sync(_read_raw, path)


def _walk(root: Path) -> tuple[Path, ...]:
    return tuple(
        path
        for path in sorted(root.rglob("*"))
        if path.is_file()
        and path.suffix.lower() in MEDIA_TYPES
        and not any(part.startswith(".") for part in path.relative_to(root).parts)
    )


def _read_raw(path: Path) -> RawDoc:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise PermanentError(f"cannot read {path}: {exc}") from exc
    return RawDoc(
        uri=str(path),
        data=data,
        media_type=media_type_for(path),
        content_hash=hashlib.sha256(data).hexdigest(),
    )
