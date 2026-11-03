"""Storage ports and their filesystem adapters: services depend on the protocol."""

from __future__ import annotations

from .uploads import (
    DEFAULT_PAGE_CACHE_ROOT,
    DEFAULT_UPLOADS_ROOT,
    MAX_NAME_CHARS,
    MAX_PAGE_CACHE_BYTES,
    MAX_UPLOAD_BYTES,
    PAGE_DPI,
    UPLOAD_URI_PREFIX,
    BlobStorage,
    BlobStore,
    PageCache,
    PageCacheStore,
    UploadStore,
    safe_name,
    sniff_media_type,
)

__all__ = [
    "DEFAULT_PAGE_CACHE_ROOT",
    "DEFAULT_UPLOADS_ROOT",
    "MAX_NAME_CHARS",
    "MAX_PAGE_CACHE_BYTES",
    "MAX_UPLOAD_BYTES",
    "PAGE_DPI",
    "UPLOAD_URI_PREFIX",
    "BlobStorage",
    "BlobStore",
    "PageCache",
    "PageCacheStore",
    "UploadStore",
    "safe_name",
    "sniff_media_type",
]
