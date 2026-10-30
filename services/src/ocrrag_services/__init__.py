"""Public surface of the use-case layer. Apps import this, never a plugin or `Pipeline`."""

from __future__ import annotations

from .documents import MEDIA_TYPES, expand_paths, media_type_for, read_raw
from .models import ServiceModel
from .principal import LOCAL_PRINCIPAL, Forbidden, Principal, Unauthenticated
from .service import (
    DEFAULT_SEARCH_K,
    MAX_FILTER_DOCUMENTS,
    MAX_INGEST_ITEMS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    DocumentInfo,
    IngestReport,
    PipelineInfo,
    PipelineService,
    SearchHit,
    SourceInfo,
    StageInfo,
)
from .sessions import (
    DEFAULT_SESSIONS_ROOT,
    ChatService,
    SessionInfo,
    SessionNotFound,
    list_sessions,
)

__all__ = [
    "DEFAULT_SEARCH_K",
    "DEFAULT_SESSIONS_ROOT",
    "LOCAL_PRINCIPAL",
    "MAX_FILTER_DOCUMENTS",
    "MAX_INGEST_ITEMS",
    "MAX_QUERY_CHARS",
    "MAX_SEARCH_CANDIDATES",
    "MAX_SEARCH_K",
    "MEDIA_TYPES",
    "MIN_SEARCH_K",
    "ChatService",
    "DocumentInfo",
    "Forbidden",
    "IngestReport",
    "PipelineInfo",
    "PipelineService",
    "Principal",
    "SearchHit",
    "ServiceModel",
    "SessionInfo",
    "SessionNotFound",
    "SourceInfo",
    "StageInfo",
    "Unauthenticated",
    "expand_paths",
    "list_sessions",
    "media_type_for",
    "read_raw",
]
