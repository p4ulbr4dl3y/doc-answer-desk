"""Public surface of the use-case layer. Apps import this, never a plugin or `Pipeline`."""

from __future__ import annotations

from ocrrag_session_jsonl import SESSION_ID_PATTERN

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
    DocumentPage,
    IngestReport,
    PipelineInfo,
    PipelineService,
    SearchHit,
    SourceInfo,
    StageInfo,
)
from .sessions import (
    DEFAULT_PAGE_SIZE,
    DEFAULT_SESSIONS_ROOT,
    MAX_PAGE_SIZE,
    ChatService,
    SessionDetail,
    SessionInfo,
    SessionMessage,
    SessionNotFound,
    SessionPage,
    list_session_page,
    list_sessions,
    read_session,
)

__all__ = [
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_SEARCH_K",
    "DEFAULT_SESSIONS_ROOT",
    "LOCAL_PRINCIPAL",
    "MAX_FILTER_DOCUMENTS",
    "MAX_INGEST_ITEMS",
    "MAX_PAGE_SIZE",
    "MAX_QUERY_CHARS",
    "MAX_SEARCH_CANDIDATES",
    "MAX_SEARCH_K",
    "MEDIA_TYPES",
    "MIN_SEARCH_K",
    "SESSION_ID_PATTERN",
    "ChatService",
    "DocumentInfo",
    "DocumentPage",
    "Forbidden",
    "IngestReport",
    "PipelineInfo",
    "PipelineService",
    "Principal",
    "SearchHit",
    "ServiceModel",
    "SessionDetail",
    "SessionInfo",
    "SessionMessage",
    "SessionNotFound",
    "SessionPage",
    "SourceInfo",
    "StageInfo",
    "Unauthenticated",
    "expand_paths",
    "list_session_page",
    "list_sessions",
    "media_type_for",
    "read_raw",
    "read_session",
]
