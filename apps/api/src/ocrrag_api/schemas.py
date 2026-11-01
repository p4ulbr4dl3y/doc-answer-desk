"""Request and response bodies. Frozen and closed: the wire shape is a contract."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Self

from litestar.datastructures import UploadFile
from ocrrag_core import Answer, SourceKind, TitleSource
from ocrrag_services import (
    DEFAULT_SEARCH_K,
    MAX_DOCUMENT_ATTR_CHARS,
    MAX_DOCUMENT_ATTRS,
    MAX_DOCUMENT_TITLE_CHARS,
    MAX_FILTER_DOCUMENTS,
    MAX_INGEST_ITEMS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    SESSION_ID_PATTERN,
    TITLE_CHARS,
    DocumentChunk,
    DocumentInfo,
    IngestReport,
    SearchHit,
    SessionInfo,
    SourceInfo,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .jobs import JobKind, JobState

MAX_PATH_CHARS = 2000
NonEmptyStr = Annotated[str, Field(min_length=1, max_length=MAX_PATH_CHARS)]
# A session id is minted by the client, so its rule belongs to the published schema, not
# only to the journal: a generated client should reject a bad id without a round trip.
SessionId = Annotated[str, Field(pattern=SESSION_ID_PATTERN)]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True, slots=True)
class UploadForm:
    """The `POST /documents` multipart body, declared so it reaches the OpenAPI schema.

    A body parsed from `request.form()` is invisible to a generated client; a dataclass
    behind `Body(media_type=MULTI_PART)` publishes the two parts. `title` is the optional
    name typed by the uploader; the core normalizes it and ignores an unusable value
    rather than repairing it (ADR-0033).
    """

    file: UploadFile
    title: str = ""


class AskRequest(ApiModel):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    # The caller mints the id, so the rule is published here rather than discovered from a
    # 500 when a bad id reaches the journal. Litestar drops `pattern` from an optional
    # union in OpenAPI, so the rule travels in the description as well: a generated client
    # must know it without reading the journal.
    session: SessionId | None = Field(
        default=None,
        description=(f"dialogue to continue; mint it yourself, it must match {SESSION_ID_PATTERN}"),
    )
    document_ids: tuple[str, ...] = Field(default=(), max_length=MAX_FILTER_DOCUMENTS)
    # Same knobs as `SearchRequest`; `None` keeps the pipeline's configured window, so an
    # existing caller sees no change (ADR-0027).
    k: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_K)
    candidates: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_CANDIDATES)
    max_per_document: int | None = Field(default=None, ge=1, le=MAX_SEARCH_K)
    # On-demand deep search: `auto` lets the configured second answerer run, and only if
    # the first one refused. Off by default, because it costs a second model loop on
    # questions that were correctly refused.
    escalation: Literal["off", "auto"] = Field(
        default="off",
        description="auto runs the pipeline's deep answerer when the first answer refused",
    )


class AskResponse(ApiModel):
    namespace: str
    answer: Answer
    session: str | None = None


class RenameRequest(ApiModel):
    """A name a person chose for a dialogue; the journal keeps the original header."""

    title: str = Field(min_length=1, max_length=TITLE_CHARS)


class DocumentMetaRequest(ApiModel):
    """What a reader may change about an indexed document (store@7).

    Both fields are optional: an absent or `null` field leaves that part alone. `attrs` is
    a merge, so only the named keys change, and an empty value removes a tag. The bounds
    are the published half of the policy; the use case repeats them for every adapter.
    """

    title: str | None = Field(default=None, min_length=1, max_length=MAX_DOCUMENT_TITLE_CHARS)
    attrs: (
        dict[
            Annotated[str, Field(max_length=MAX_DOCUMENT_ATTR_CHARS)],
            Annotated[str, Field(max_length=MAX_DOCUMENT_ATTR_CHARS)],
        ]
        | None
    ) = Field(default=None, max_length=MAX_DOCUMENT_ATTRS)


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


class JobFailure(ApiModel):
    """One unit that did not reach the index, named as the job named it."""

    target: str
    error: str


class JobStatus(ApiModel):
    job_id: str
    state: JobState
    # The goal as data: a client words `upload`/`sources`/`paths`/`corpus` itself.
    kind: JobKind
    targets: tuple[str, ...] = ()
    current: str = ""
    # What the pipeline is doing with `current`; a client translates the tokens into words.
    stage: str = ""
    total: int | None
    processed: int
    error: str | None = None
    # A retry names the failed parent; empty for a job the client submitted directly.
    retry_of: str = ""
    failures: tuple[JobFailure, ...] = ()
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    documents: tuple[IngestReport, ...] = ()


class JobsResponse(ApiModel):
    jobs: tuple[JobStatus, ...]


class DocumentsResponse(ApiModel):
    """One page of the corpus; `next_after` is the cursor for the next one."""

    namespace: str
    documents: tuple[DocumentInfo, ...]
    total: int
    next_after: str | None = None


class SourcesResponse(ApiModel):
    """What the connector can ingest: a browser cannot enumerate a server's filesystem."""

    namespace: str
    sources: tuple[SourceInfo, ...]
    # The list's own address: a plugin name and its configured root when the stage has one.
    connector: str = ""
    location: str = ""


class ChunksResponse(ApiModel):
    """One document's text, optionally a page window: what a citation points at."""

    namespace: str
    document_id: str
    source: str = ""
    chunks: tuple[DocumentChunk, ...] = ()


class CellResponse(ApiModel):
    """A table cell with declared spans; the client draws the merge, the server keeps it."""

    text: str = ""
    rowspan: int = 1
    colspan: int = 1
    header: bool = False


class RowResponse(ApiModel):
    cells: tuple[CellResponse, ...] = ()


class TableResponse(ApiModel):
    rows: tuple[RowResponse, ...] = ()


class BlockResponse(ApiModel):
    """A typed OCR block. `tables` is data: a client renders cells, never markup.

    `bbox` is a list, not a tuple: a generated client flattens a tuple to `number[]`
    anyway, so promising an exact length here would only make the promise unreachable.
    """

    block_id: str
    type: str
    text: str
    bbox: list[float] | None = None
    tables: tuple[TableResponse, ...] = ()


class PageResponse(ApiModel):
    index: int
    width: int = 0
    height: int = 0
    blocks: tuple[BlockResponse, ...] = ()


class PagesResponse(ApiModel):
    """The canonical document: what OCR saw, before chunking touched it.

    `title` is what a client shows; `title_source` says whether the uploader or the OCR
    chose it; `heading` is always the OCR heading. `pages` is empty for an unknown id,
    which a reader shows as "not found" rather than falling back to chunks.
    """

    namespace: str
    document_id: str
    source: str = ""
    source_name: str = ""
    content_hash: str = ""
    media_type: str = ""
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    origin: SourceKind = ""
    page_count: int = 0
    pages: tuple[PageResponse, ...] = ()


class MeResponse(ApiModel):
    """What this caller may do, so a client hides actions its token cannot exercise.

    No subject: a token's identity is a digest prefix, and the caller does not need it to
    render a screen. Scopes are their own permission model, not a leak of anyone else's.
    """

    kind: Literal["local", "token"]
    scopes: tuple[str, ...]


class SessionsResponse(ApiModel):
    sessions: tuple[SessionInfo, ...]
    next_before: str | None = None


__all__ = [
    "AskRequest",
    "AskResponse",
    "ChunksResponse",
    "DocumentMetaRequest",
    "DocumentsResponse",
    "IngestAccepted",
    "IngestRequest",
    "JobStatus",
    "JobsResponse",
    "MeResponse",
    "RenameRequest",
    "SearchRequest",
    "SearchResponse",
    "SessionsResponse",
    "SourcesResponse",
]
