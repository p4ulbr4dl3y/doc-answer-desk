"""Request and response bodies. Frozen and closed: the wire shape is a contract."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Self

from litestar.datastructures import UploadFile
from ocrrag_core import Answer, SourceKind, TitleSource
from ocrrag_services import (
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
    BlockView,
    CellView,
    DocumentChunk,
    DocumentFacets,
    DocumentInfo,
    IngestReport,
    PageView,
    RowView,
    SearchHit,
    SessionInfo,
    SourceInfo,
    TableView,
)
from ocrrag_services.jobs import JobKind, JobState
from ocrrag_services.keys import MAX_KEY_NAME
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_PATH_CHARS = 2000
NonEmptyStr = Annotated[str, Field(min_length=1, max_length=MAX_PATH_CHARS)]


def _no_blank_items(values: tuple[str, ...]) -> tuple[str, ...]:
    """A blank item is a caller bug; reject it here instead of failing a background job."""
    if any(not value.strip() for value in values):
        raise ValueError("entries must not be blank")
    return values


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

    @field_validator("document_ids")
    @classmethod
    def _document_ids_are_not_blank(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _no_blank_items(values)


class AskResponse(ApiModel):
    namespace: str
    answer: Answer
    session: str | None = None
    question_seq: int = 0
    message_seq: int = 0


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
    # Omitted rather than filled in by a client: the default window is this constant, and a
    # copy in the browser would keep sending the old one after it changed here.
    k: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_K)
    candidates: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_CANDIDATES)
    max_per_document: int | None = Field(default=None, ge=1, le=MAX_SEARCH_K)

    @field_validator("document_ids")
    @classmethod
    def _document_ids_are_not_blank(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _no_blank_items(values)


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
    part of the contract for no benefit. `paths` is local-only: a token cannot ask the
    server to read a file it names.
    """

    paths: tuple[NonEmptyStr, ...] = Field(default=(), max_length=MAX_INGEST_ITEMS)
    sources: tuple[NonEmptyStr, ...] = Field(default=(), max_length=MAX_INGEST_ITEMS)

    @field_validator("paths", "sources")
    @classmethod
    def _inputs_are_not_blank(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _no_blank_items(values)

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
    batch_action: str = ""
    batch_ids: tuple[str, ...] = ()
    reread_id: str = ""


class JobsResponse(ApiModel):
    jobs: tuple[JobStatus, ...]


class DocumentsResponse(ApiModel):
    """One page of the corpus; `next_after` is the cursor for the next one.

    `total` counts the corpus the filters leave; `facets` counts it after `q` but before
    `origin`/`attrs`, so a chip the reader did not pick still shows how many it would leave.
    """

    namespace: str
    documents: tuple[DocumentInfo, ...]
    total: int
    next_after: str | None = None
    facets: DocumentFacets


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
    text_plain: str = ""
    bbox: list[float] | None = None
    tables: tuple[TableResponse, ...] = ()


class PageResponse(ApiModel):
    index: int
    width: int = 0
    height: int = 0
    blocks: tuple[BlockResponse, ...] = ()


class PagesResponse(ApiModel):
    """The canonical document: what OCR saw, before chunking touched it.

    `display_name` is what a client shows — the one rule, decided on the server
    (`ocrrag_core.titles`); `title_source` says whether the uploader or the OCR chose the
    title and `heading` is always the OCR heading, which is not always the name. `pages` is
    empty for an unknown id, which a reader shows as "not found" rather than falling back
    to chunks.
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
    display_name: str = ""


class RegionRequest(ApiModel):
    """The rectangle to read, in the page's own units: left, top, right, bottom.

    Fractions would move when a page is re-rendered at another size; points of the page do
    not. The server clips the rectangle to the scan and refuses a smudge.
    """

    box: tuple[float, float, float, float]


class BlockEdit(ApiModel):
    """One block of a corrected page: what the editor rewrites, and only that.

    `text` is the markup the editor edits and saves back. `text_plain` is accepted and
    ignored: a client may echo the block it read, and the server derives the plain twin with
    the same `plain_text` the read side uses - so the two sides cannot drift and a caller
    cannot send a plain twin that disagrees with its own markup.
    """

    block_id: str = ""
    type: str = "text"
    text: str = ""
    text_plain: str | None = None
    bbox: list[float] | None = None
    tables: tuple[TableResponse, ...] = ()

    def to_view(self) -> BlockView:
        bbox = (
            (self.bbox[0], self.bbox[1], self.bbox[2], self.bbox[3])
            if self.bbox is not None and len(self.bbox) == 4
            else None
        )
        return BlockView(
            block_id=self.block_id,
            type=self.type,  # type: ignore[arg-type]
            text=self.text,
            bbox=bbox,
            tables=tuple(
                TableView(
                    rows=tuple(
                        RowView(
                            cells=tuple(
                                CellView(
                                    text=cell.text,
                                    rowspan=cell.rowspan,
                                    colspan=cell.colspan,
                                    header=cell.header,
                                )
                                for cell in row.cells
                            )
                        )
                        for row in table.rows
                    )
                )
                for table in self.tables
            ),
        )


class PageEdit(ApiModel):
    index: int = Field(ge=0)
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    blocks: tuple[BlockEdit, ...] = ()

    def to_view(self) -> PageView:
        return PageView(
            index=self.index,
            width=self.width,
            height=self.height,
            blocks=tuple(block.to_view() for block in self.blocks),
        )


class PageLayoutRequest(ApiModel):
    """A corrected page and the revision the writer saw.

    The page travels in the shape a reader received, minus the fields the server derives
    (`text_plain`): a version is read, not diffed, and the machine page it replaces is
    fingerprinted by the server from the page it already holds - a client cannot be the
    witness of what it is overwriting.
    """

    page: PageEdit
    expected_revision: int = Field(default=0, ge=0)


class MeResponse(ApiModel):
    """What this caller may do, so a client hides actions its token cannot exercise.

    No subject: a token's identity is a digest prefix, and the caller does not need it to
    render a screen. Scopes are their own permission model, not a leak of anyone else's.

    `name` is the key's own name - "Дмитрий К.", not a username. A deployment-file token has
    none: it belongs to whoever runs the process, and inventing a name for it would put a
    person on a screen where there is no person.
    """

    kind: Literal["local", "token"]
    scopes: tuple[str, ...]
    name: str | None = None


class KeyUsageResponse(ApiModel):
    """Aggregates only: what a key did, never which documents or questions it touched."""

    requests: int = 0
    questions: int = 0
    searches: int = 0
    uploads: int = 0
    refusals: int = 0


class KeyView(ApiModel):
    """One key as an administrator sees it: no secret, and no way to ask for one."""

    id: str
    name: str
    hint: str
    scopes: tuple[str, ...]
    status: Literal["active", "expired", "revoked"]
    created_at: datetime
    created_by: str
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None
    usage: KeyUsageResponse = Field(default_factory=KeyUsageResponse)


class KeysResponse(ApiModel):
    keys: tuple[KeyView, ...]
    # The one number an administrator acts on: live keys nobody used in a month.
    stale: int = 0


class CreateKeyRequest(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=MAX_KEY_NAME)]
    scopes: Annotated[tuple[str, ...], Field(min_length=1)]
    # Omitted means the store applies the mandatory default lifetime (90 days).
    expires_at: datetime | None = None


class UpdateKeyRequest(ApiModel):
    """Every field is optional, and the two absences differ.

    A field that is not in the body means "leave it". Expiry can be extended, but never
    cleared: every managed key remains time-bounded.
    """

    name: Annotated[str, Field(min_length=1, max_length=MAX_KEY_NAME)] | None = None
    scopes: Annotated[tuple[str, ...], Field(min_length=1)] | None = None
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def _at_least_one_field(self) -> Self:
        if not ({"name", "scopes", "expires_at"} & self.model_fields_set):
            raise ValueError("nothing to change")
        return self


class CreatedKeyResponse(ApiModel):
    """The only response that ever carries a secret: shown once, then unrecoverable."""

    key: KeyView
    secret: str


class AuditEventResponse(ApiModel):
    at: datetime
    actor: str
    action: Literal["create", "update", "rotate", "revoke"]
    key_id: str
    name: str
    detail: str = ""


class KeyAuditResponse(ApiModel):
    events: tuple[AuditEventResponse, ...]


class SessionsResponse(ApiModel):
    sessions: tuple[SessionInfo, ...]
    next_before: str | None = None


class FieldError(ApiModel):
    """One rejected input: the key as the caller sent it, and the reason it was refused."""

    key: str
    message: str


class ErrorDetail(ApiModel):
    """A refusal in the one envelope every endpoint uses (ADR-0023).

    `code` is the stable part: `NotFound`, `ValidationError`, `RateLimited`, or the name of a
    domain error such as `PermanentError`. A client branches on it, never on the sentence.
    """

    code: str
    message: str
    fields: tuple[FieldError, ...] = ()


class ErrorResponse(ApiModel):
    """The published error envelope: a generated client can type every refusal."""

    error: ErrorDetail


__all__ = (
    "AskRequest",
    "AskResponse",
    "AuditEventResponse",
    "ChunksResponse",
    "CreateKeyRequest",
    "CreatedKeyResponse",
    "DocumentMetaRequest",
    "DocumentsResponse",
    "ErrorResponse",
    "IngestAccepted",
    "IngestRequest",
    "JobStatus",
    "JobsResponse",
    "KeyAuditResponse",
    "KeyUsageResponse",
    "KeyView",
    "KeysResponse",
    "MeResponse",
    "RenameRequest",
    "SearchRequest",
    "SearchResponse",
    "SessionsResponse",
    "SourcesResponse",
)
