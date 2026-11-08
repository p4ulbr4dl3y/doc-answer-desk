"""Response and data-transfer models of the use-case layer.

They live apart from `PipelineService` because they change for one reason — the wire
shape a caller consumes — while the service changes for another: which use cases exist.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self

from ocrrag_core import (
    BBox,
    Block,
    Chunk,
    DocumentStat,
    Hit,
    IngestResult,
    ScoreKind,
    SourceKind,
    TitleSource,
    match_window,
)
from pydantic import Field

from .keys.model import DEFAULT_KEY_TTL_DAYS, DEFAULT_MAX_KEY_TTL_DAYS
from .models import ServiceModel
from .page_views import (
    BlockView,
    CellView,
    DocumentPages,
    DocumentReview,
    PageLayout,
    PageReviewView,
    PageView,
    RowView,
    TableView,
)
from .policy import PROVENANCE_ATTRS, SEARCH_SNIPPET_CHARS
from .regions import page_rect


class StageInfo(ServiceModel):
    port: str
    plugin: str


class SourceInfo(ServiceModel):
    """One discovered corpus entry and the document it already is, if any.

    `document_id` is empty when the index holds nothing for this uri. The pairing is by
    address, not by content: a source list has to stay cheap, so it never fetches or hashes
    anything. Bytes are compared only by `POST /sources/scan`, which reads every file.

    `title`, `pages` and `chunks` are copied from the stored document, so a list can show
    the name the corpus already uses instead of a file name. They stay empty/zero for a
    source the index does not hold. `size` is the connector's discovery attribute; `0` means
    the connector did not report one, not a zero-byte file.
    """

    uri: str
    document_id: str = ""
    title: str = ""
    pages: int = 0
    chunks: int = 0
    size: int = 0


class SourcesView(ServiceModel):
    """What the connector offers plus the address it was configured with.

    `connector` is the plugin name; `location` is the connector's configured root when the
    stage has one. A list without its address is a list from nowhere, so both travel with
    the entries rather than being guessed by a client.
    """

    sources: tuple[SourceInfo, ...] = ()
    connector: str = ""
    location: str = ""


class KeyTtlDays(ServiceModel):
    """How long a newly issued key lives, and the longest a deployment allows.

    The default is the documented `DEFAULT_KEY_TTL_DAYS`, but a deployment may lower the
    ceiling (`OCRAG_KEYS_MAX_TTL_DAYS`), and the server then issues the shorter of the two.
    A form that offered the constant instead would propose a lifetime the server refuses.
    """

    default: int
    max: int


class PipelineInfo(ServiceModel):
    corpus: str
    corpus_version: str
    namespace: str
    index_hash: str
    pipeline_hash: str
    stages: tuple[StageInfo, ...]
    # The plugin of the second answerer, empty when this pipeline escalates to nobody.
    # A screen offers the deeper search on what the pipeline holds, not on what the API
    # accepts: `escalation=auto` is legal against a one-answerer build and does nothing.
    escalation: str = ""
    # What a key form may offer. A build with no keyring still answers: the lifetime is a
    # constant of the service, and a screen that asked for it would otherwise have to guess
    # that this build has no keys.
    key_ttl: KeyTtlDays = Field(
        # A factory, not a value: a shared instance would be one object printed into the
        # OpenAPI schema as a bare class name, and the schema export would fail on it.
        default_factory=lambda: KeyTtlDays(
            default=DEFAULT_KEY_TTL_DAYS, max=DEFAULT_MAX_KEY_TTL_DAYS
        )
    )


class DocumentNotFound(Exception):
    """No document with that id in this namespace. The adapter answers 404."""


class SourceGone(Exception):
    """The bytes behind an indexed document are no longer reachable.

    Not a server fault and not a 404: the text and its citations are still valid, but the
    scan cannot be drawn. A client shows the stored text and says the page is unavailable
    instead of offering a broken image (ADR-0033).
    """


class IngestReport(ServiceModel):
    """What one ingest produced, in the same vocabulary as a document list row.

    `title`, `title_source`, `source_name` and `origin` are copied from the stored document,
    so a job card can name a document without asking the corpus or guessing from a uri
    (ADR-0033). `pages` is empty for a deduplicated upload that reported a stat instead.
    `kept` counts the pages a re-read left as they were because a person corrected them: a
    re-read that quietly keeps work must be as visible as one that quietly overwrote it.
    """

    document_id: str
    source: str
    pages: int
    chunks: int
    namespace: str
    source_name: str = ""
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    origin: SourceKind = ""
    kept: int = 0

    @classmethod
    def from_result(cls, result: IngestResult) -> Self:
        document = result.document
        return cls(
            document_id=document.id,
            source=document.source,
            pages=len(document.pages),
            chunks=len(result.chunks),
            namespace=result.namespace,
            source_name=document.source_name,
            title=document.title,
            title_source=document.title_source,
            heading=document.heading,
            origin=document.origin,
            kept=len(result.kept_pages),
        )

    @classmethod
    def from_stat(cls, namespace: str, stat: DocumentStat) -> Self:
        return cls(
            document_id=stat.document_id,
            source=stat.source,
            pages=stat.chunks and stat.page_to - stat.page_from + 1,
            chunks=stat.chunks,
            namespace=namespace,
            source_name=stat.source_name,
            title=stat.title,
            title_source=stat.title_source,
            heading=stat.heading,
            origin=stat.origin,
        )


class DeleteReport(ServiceModel):
    """What a hard delete removed; 0 chunks means the id was not indexed."""

    namespace: str
    document_id: str
    chunks: int


class ReindexReport(ServiceModel):
    """What re-chunking one document wrote: the count is the confirmation, not the promise."""

    namespace: str
    document_id: str
    chunks: int


def _box_tuple(box: BBox) -> tuple[float, float, float, float]:
    """A `BBox` in the order the crop works in: left, top, right, bottom."""
    return (box.x0, box.y0, box.x1, box.y1)


def _box(
    rect: tuple[float, float, float, float],
    *,
    page_size: tuple[float, float],
    raster: tuple[int, int],
) -> BBox:
    """The clipped rectangle back in the page's units: the answer names what was read."""
    x0, y0, x1, y1 = page_rect(rect, page_size=page_size, raster=raster)
    return BBox(x0=x0, y0=y0, x1=x1, y1=y1)


class RegionReport(ServiceModel):
    """A rectangle of one page, read: text a person may accept, not text that is now true.

    Nothing was written. The blocks are in the page's own units, so an editor can append them
    to the page it is fixing and save it through the one write path.
    """

    namespace: str
    document_id: str
    index: int
    box: BBox
    blocks: tuple[Block, ...]


class RereadPageReport(ServiceModel):
    """One page read again: the machine's new reading replaced the old, chunks follow.

    The blocks come back so the answer is checkable without a second request, and because
    they are what changed: a page matching its old reading is a fact a caller may want to
    see, not a silent no-op.
    """

    namespace: str
    document_id: str
    index: int
    blocks: tuple[Block, ...]
    chunks: int


class StagedUpload(ServiceModel):
    """Bytes that are already on disk and can be ingested by id.

    `upload_id` is the SHA-256 of the content: the blob address, the dedupe key and the
    value `ingest_upload` accepts. A client neither chooses it nor learns a filesystem
    path (ADR-0033).
    """

    upload_id: str
    name: str
    media_type: str
    size: int


ScanState = Literal["added", "changed", "unchanged", "missing"]


class SourceChange(ServiceModel):
    """One connector entry and what the index already holds for it."""

    uri: str
    state: ScanState
    document_id: str = ""


class ScanReport(ServiceModel):
    """Connector entries grouped by what a re-ingest would do.

    `changed` and `missing` name the document currently indexed for that uri, so a client
    can show what would be replaced or removed. A scan changes nothing: it only fetches and
    hashes, and every decision comes from a stored hash or uri (ADR-0033).
    """

    namespace: str
    added: tuple[SourceChange, ...] = ()
    changed: tuple[SourceChange, ...] = ()
    unchanged: tuple[SourceChange, ...] = ()
    missing: tuple[SourceChange, ...] = ()
    scanned_at: datetime


class SearchHit(ServiceModel):
    """One ranked chunk on the wire: no index internals, only what a caller can use.

    `score_kind` travels with the score because dense, lexical, RRF and rerank scores are
    not comparable with each other (ADR-0012).
    """

    chunk_id: str
    document_id: str
    page_from: int
    page_to: int
    text: str
    score: float
    score_kind: ScoreKind
    source: str = ""
    snippet: str = ""
    """A window of `text` around the words that matched, cut by sentence, with `…` at a cut.

    The window is a row's budget, not a passage's: a list is scanned, so the row prints the
    match and what follows it, and the whole fragment is one click away on its page. The
    panel's citation window (600) is read, not scanned, which is why it is longer.

    The chunk is what the index holds; the window is what the reader came for. A chunk runs
    to `max_hit_chars` (3200), and its head is where the previous chunk ended, so a client
    that prints `text` shows ten percent of the passage and usually not the part that
    matched the query - the same defect ADR-0045 fixed for citations. Client-side clipping
    cannot repair it: the words are past the clip.
    """

    @classmethod
    def from_hit(cls, hit: Hit, *, claim: str = "") -> Self:
        return cls(
            chunk_id=hit.chunk.id,
            document_id=hit.chunk.document_id,
            page_from=hit.chunk.page_from,
            page_to=hit.chunk.page_to,
            text=hit.chunk.text,
            score=hit.score,
            score_kind=hit.score_kind,
            source=hit.source,
            snippet=match_window(
                hit.chunk.text,
                claim=claim or None,
                limit=SEARCH_SNIPPET_CHARS,
            ),
        )


class DocumentInfo(ServiceModel):
    """One indexed document as the store sees it: the values `document_ids` accepts.

    `title` is what a client shows, `source_name` is the file it came from, and
    `title_source` says who chose the name. `heading` keeps the OCR heading even when the
    uploader overrode it, `origin` says how the bytes entered the index (store@6), and
    `attrs` are the tags a reader can filter by (store@7).

    `attrs` leaves out the provenance keys the OCR plugins write into the same field
    (`dpi`, `ocr`, block counts): a screen must not have to know them to avoid printing
    engine parameters as if the reader had typed them. The rule lives on the server so
    every client inherits it instead of carrying its own copy (ADR-0065) — the store keeps
    the raw map, which is still what a filter over chunks sees.
    """

    document_id: str
    chunks: int
    page_from: int
    page_to: int
    source: str = ""
    source_name: str = ""
    content_hash: str = ""
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    origin: SourceKind = ""
    attrs: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def from_stat(cls, stat: DocumentStat) -> Self:
        return cls(
            document_id=stat.document_id,
            chunks=stat.chunks,
            page_from=stat.page_from,
            page_to=stat.page_to,
            source=stat.source,
            source_name=stat.source_name,
            content_hash=stat.content_hash,
            title=stat.title,
            title_source=stat.title_source,
            heading=stat.heading,
            origin=stat.origin,
            attrs={key: value for key, value in stat.attrs.items() if key not in PROVENANCE_ATTRS},
        )


class OriginFacet(ServiceModel):
    """One origin bucket and how many documents it would leave."""

    origin: str
    count: int


class AttrFacet(ServiceModel):
    """One reader tag (key and value) and how many documents carry it."""

    key: str
    value: str
    count: int


class DocumentFacets(ServiceModel):
    """What the corpus behind `q` is made of, counted by the server over all of it.

    Counted after `q` and before `origin`/`attrs`, so picking a chip never erases the
    alternatives the reader did not pick, while a text search still narrows the facets
    (ADR-0065). Provenance keys never appear here: they are not reader tags.
    """

    origins: tuple[OriginFacet, ...] = ()
    attrs: tuple[AttrFacet, ...] = ()


class DocumentPage(ServiceModel):
    """One page of the corpus, ordered by `document_id`.

    `next_after` is the `document_id` to pass as `after` for the next page; `total` is the
    whole corpus, so a client can say "1-50 of 320" without a second request or a guess.
    `facets` describes the same set the list describes, counted before the chips narrow it.
    """

    namespace: str
    documents: tuple[DocumentInfo, ...] = ()
    total: int = 0
    next_after: str | None = None
    facets: DocumentFacets = DocumentFacets()


def _corpus_name(stat: DocumentStat) -> str:
    """The name a reader sees, for filtering and title order.

    The same precedence as the client: the document's own title, then the file name from
    the source, then the bare id. No slug is prettified.
    """
    if stat.title.strip():
        return stat.title.strip()
    for value in (stat.source_name, stat.source):
        name = value.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if name:
            return name
    return stat.document_id


class DocumentChunk(ServiceModel):
    """One stored chunk on the wire: text and the pages it covers, no index internals."""

    chunk_id: str
    document_id: str
    page_from: int
    page_to: int
    text: str

    @classmethod
    def from_chunk(cls, chunk: Chunk) -> Self:
        return cls(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            page_from=chunk.page_from,
            page_to=chunk.page_to,
            text=chunk.text,
        )


class DocumentChunks(ServiceModel):
    """The evidence behind a citation: one document's chunks, optionally a page window.

    `source` is here because a client opening a citation needs the document's name in the
    same round trip. An unknown document is an empty window, not an error: a stale
    citation is not the server's fault (ADR-0029).
    """

    namespace: str
    document_id: str
    source: str = ""
    chunks: tuple[DocumentChunk, ...] = ()


__all__ = [
    "BlockView",
    "CellView",
    "DeleteReport",
    "DocumentChunk",
    "DocumentChunks",
    "DocumentInfo",
    "DocumentNotFound",
    "DocumentPage",
    "DocumentPages",
    "DocumentReview",
    "IngestReport",
    "PageLayout",
    "PageReviewView",
    "PageView",
    "PipelineInfo",
    "RegionReport",
    "ReindexReport",
    "RereadPageReport",
    "RowView",
    "ScanReport",
    "ScanState",
    "SearchHit",
    "SourceChange",
    "SourceGone",
    "SourceInfo",
    "SourcesView",
    "StageInfo",
    "StagedUpload",
    "TableView",
    "_box",
    "_box_tuple",
    "_corpus_name",
]
