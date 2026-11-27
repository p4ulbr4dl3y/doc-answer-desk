"""Filesystem connector: recursive glob discovery, byte-exact fetch, no path traversal."""

from __future__ import annotations

import hashlib
import sys
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final

import anyio
from ocrrag_core.errors import ConfigError, PermanentError, UnsupportedFormat
from ocrrag_core.ports import PluginDeps
from ocrrag_core.types import Capabilities, ConnectorInfo, RawDoc, SourceRef
from pydantic import BaseModel, ConfigDict

DEFAULT_PATTERNS: tuple[str, ...] = (
    "**/*.pdf",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.webp",
    "**/*.tiff",
    "**/*.tif",
    "**/*.bmp",
    "**/*.gif",
    "**/*.docx",
    "**/*.xlsx",
    "**/*.pptx",
    "**/*.csv",
    "**/*.md",
    "**/*.markdown",
    "**/*.html",
    "**/*.htm",
    "**/*.txt",
)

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
        ".gif": "image/gif",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".csv": "text/csv",
        ".md": "text/markdown",
        ".markdown": "text/markdown",
        ".html": "text/html",
        ".htm": "text/html",
        ".txt": "text/plain",
    }
)

# Patterns are case-sensitive everywhere (`test_patterns_are_case_sensitive`). On Windows
# `Path.glob` folds case by default, so `*.jpeg` also took `UPPER.JPEG` and the same root
# listed different documents on a Windows workstation than on the Linux server.
_CASE_SENSITIVE: Final[dict[str, bool]] = (
    {"case_sensitive": True} if sys.version_info >= (3, 12) else {}
)


class FilesSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    root: Path
    patterns: tuple[str, ...] = DEFAULT_PATTERNS


def _media_type(suffix: str) -> str:
    try:
        return MEDIA_TYPES[suffix.lower()]
    except KeyError as exc:
        raise UnsupportedFormat(f"no media type for suffix {suffix!r}") from exc


class FilesConnector:
    """Serves every matching file under `root`; uris are root-relative posix paths."""

    name = "files"
    protocol_version = "connector@2"
    settings_model = FilesSettings
    capabilities = Capabilities()

    def __init__(self) -> None:
        self._root = Path(".")
        self._patterns: tuple[str, ...] = DEFAULT_PATTERNS

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        settings = FilesSettings.model_validate(config)
        root = settings.root.expanduser().resolve()
        if not await anyio.to_thread.run_sync(root.is_dir):
            raise ConfigError(f"connector root is not a directory: {settings.root}")
        self._root = root
        self._patterns = settings.patterns

    async def aclose(self) -> None:
        """No handles are held: every fetch opens and closes its own file."""

    def describe(self) -> ConnectorInfo:
        return ConnectorInfo(name=self.name, location=str(self._root))

    async def discover(self) -> AsyncIterator[SourceRef]:
        for ref in await anyio.to_thread.run_sync(self._scan):
            yield ref

    async def fetch(self, ref: SourceRef) -> RawDoc:
        path = self._resolve(ref.uri)
        data = await anyio.to_thread.run_sync(path.read_bytes)
        return RawDoc(
            uri=ref.uri,
            data=data,
            media_type=_media_type(path.suffix),
            content_hash=hashlib.sha256(data).hexdigest(),
        )

    # --- internals ---------------------------------------------------------

    def _scan(self) -> list[SourceRef]:
        """Deterministic: matches are deduplicated and sorted by uri; hidden parts skipped."""
        found: dict[str, Path] = {}
        for pattern in self._patterns:
            for path in self._root.glob(pattern, **_CASE_SENSITIVE):
                if not path.is_file():
                    continue
                # A symlink can point outside the root while its lexical name stays inside:
                # resolve before trusting the match, or discovery becomes a file leak.
                if not path.resolve().is_relative_to(self._root):
                    continue
                relative = path.relative_to(self._root)
                if any(part.startswith(".") for part in relative.parts):
                    continue
                found[relative.as_posix()] = relative
        refs: list[SourceRef] = []
        for uri in sorted(found):
            info = (self._root / found[uri]).stat()
            refs.append(
                SourceRef(
                    uri=uri,
                    attrs={"size": str(info.st_size), "mtime": str(info.st_mtime)},
                )
            )
        return refs

    def _resolve(self, uri: str) -> Path:
        candidate = (self._root / uri).resolve()
        if not candidate.is_relative_to(self._root):
            raise ConfigError(f"uri {uri!r} points outside the connector root")
        if not candidate.is_file():
            raise PermanentError(f"no such file under the connector root: {uri}")
        return candidate


__all__ = ["DEFAULT_PATTERNS", "MEDIA_TYPES", "FilesConnector", "FilesSettings"]
