"""Request and response bodies. Frozen and closed: the wire shape is a contract."""

from __future__ import annotations

from ocrrag_core import Answer
from ocrrag_services import (
    DEFAULT_SEARCH_K,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    SearchHit,
    SessionInfo,
)
from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AskRequest(ApiModel):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    session: str | None = None
    document_ids: tuple[str, ...] = ()


class AskResponse(ApiModel):
    namespace: str
    answer: Answer
    session: str | None = None


class SearchRequest(ApiModel):
    """Read-only retrieval: the body, not a query string, because queries get long."""

    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    document_ids: tuple[str, ...] = ()
    k: int = Field(default=DEFAULT_SEARCH_K, ge=MIN_SEARCH_K, le=MAX_SEARCH_K)
    candidates: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_CANDIDATES)
    max_per_document: int | None = Field(default=None, ge=1, le=MAX_SEARCH_K)


class SearchResponse(ApiModel):
    namespace: str
    hits: tuple[SearchHit, ...]


class IngestAccepted(ApiModel):
    job_id: str
    state: str


class JobStatus(ApiModel):
    job_id: str
    state: str
    total: int | None
    processed: int
    error: str | None = None


class SessionsResponse(ApiModel):
    sessions: tuple[SessionInfo, ...]


__all__ = [
    "AskRequest",
    "AskResponse",
    "IngestAccepted",
    "JobStatus",
    "SearchRequest",
    "SearchResponse",
    "SessionsResponse",
]
