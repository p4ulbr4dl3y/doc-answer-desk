"""Zip security bounds for Office XML archives to prevent denial of service."""

from __future__ import annotations

import io
import zipfile
from typing import Final

from ocrrag_core import PermanentError, UnsupportedFormat

MAX_ZIP_ENTRIES: Final = 1000
MAX_UNCOMPRESSED_BYTES: Final = 64 * 1024 * 1024  # 64 MB
_MAX_RATIO: Final = 100
_RATIO_THRESHOLD_BYTES: Final = 1024 * 1024  # 1 MB


def check_zip_bomb(data: bytes) -> None:
    """Verify zip archive bounds to prevent zip bomb denial-of-service."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infolist = zf.infolist()
            if len(infolist) > MAX_ZIP_ENTRIES:
                raise PermanentError(
                    f"zip entries limit exceeded: {len(infolist)} > {MAX_ZIP_ENTRIES}"
                )
            total_size = sum(info.file_size for info in infolist)
            if total_size > MAX_UNCOMPRESSED_BYTES:
                raise PermanentError(
                    f"zip uncompressed size limit exceeded: {total_size} > {MAX_UNCOMPRESSED_BYTES}"
                )
            for info in infolist:
                if (
                    info.compress_size > 0
                    and info.file_size > _RATIO_THRESHOLD_BYTES
                    and info.file_size / info.compress_size > _MAX_RATIO
                ):
                    raise PermanentError("zip bomb detected: suspicious compression ratio")
    except zipfile.BadZipFile as exc:
        raise UnsupportedFormat(f"invalid zip archive: {exc}") from exc
