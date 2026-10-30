"""Request and response bodies. Frozen and closed: the wire shape is a contract."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from ocrrag_core import Answer
from ocrrag_services import (
    DEFAULT_SEARCH_K,
    MAX_FILTER_DOCUMENTS,
    MAX_INGEST_ITEMS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    DocumentInfo,
    IngestReport,
    SearchHit,
    SessionInfo,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .jobs import JobState

MAX_PATH_CHARS = 2000
NonEmptyStr = Annotated[str, Field(min_length=1, max_length=MAX_PATH_CHARS)]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AskRequest(ApiModel):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    session: str | None = None
    document_ids: tuple[str, ...] = Field(default=(), max_length=MAX_FILTER_DOCUMENTS)
    # Same knobs as `SearchRequest`; `None` keeps the pipeline's configured window, so an
    # existing caller sees no change (ADR-0027).
    k: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_K)
    candidates: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_CANDIDATES)


class AskResponse(ApiModel):
    namespace: str
    answer: Answer
    session: str | None = None


class SearchRequest(ApiModel):
    """Read-only retrieval: the body, not a query string, because queries get long."""

    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    document_ids: tuple[str, ...] = Field(default=(), max_length=MAX_FILTER_DOCUMENTS)
    k: int = Field(default=DEFAULT_SEARCH_K, ge=MIN_SEARCH_K, le=MAX_SEARCH_K)
    candidates: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_CANDIDATES)
    max_per_document: int | None = Field(default=None, ge=1, le=MAX_SEARCH_K)


class SearchResponse(ApiModel):
    namespace: str
    hits: tuple[SearchHit, ...]


class IngestAccepted(ApiModel):
    job_id: str
    state: JobState


class IngestRequest(ApiModel):
    """What to ingest. No body means the connector's corpus, like `ocrrag index`.

    Paths and sources are mutually exclusive: one names files on this host, the other
    names connector entries. Accepting both would make the order of two ingest streams
    part of the contract for no benefit.
    """

    paths: tuple[NonEmptyStr, ...] = Field(default=(), max_length=MAX_INGEST_ITEMS)
    sources: tuple[NonEmptyStr, ...] = Field(default=(), max_length=MAX_INGEST_ITEMS)

    @model_validator(mode="after")
    def _one_input(self) -> Self:
        if self.paths and self.sources:
            raise ValueError("paths and sources are mutually exclusive")
        return self


class JobStatus(ApiModel):
    job_id: str
    state: JobState
    total: int | None
    processed: int
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    documents: tuple[IngestReport, ...] = ()


class JobsResponse(ApiModel):
    jobs: tuple[JobStatus, ...]


class DocumentsResponse(ApiModel):
    namespace: str
    documents: tuple[DocumentInfo, ...]


class SessionsResponse(ApiModel):
    sessions: tuple[SessionInfo, ...]
    next_before: str | None = None


__all__ = [
    "AskRequest",
    "AskResponse",
    "DocumentsResponse",
    "IngestAccepted",
    "IngestRequest",
    "JobStatus",
    "JobsResponse",
    "SearchRequest",
    "SearchResponse",
    "SessionsResponse",
]
