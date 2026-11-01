"""Use cases over one built pipeline: the only composition root above the core.

The service loads a spec, resolves plugins through the registry (entry points, never
imports), owns the pipeline lifecycle and returns data. Argparse, stdout, HTTP and
sessions belong to the apps layer.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

import anyio
import yaml
from ocrrag_core import (
    Answer,
    Block,
    Chunk,
    ConfigError,
    Document,
    DocumentStat,
    Hit,
    IngestResult,
    Page,
    Pipeline,
    RawDoc,
    Registry,
    ScoreKind,
    SourceKind,
    SourceRef,
    StoreFilter,
    TitleSource,
    Turn,
    dedupe_by_document,
    load_spec,
)
from pydantic import ValidationError

from .documents import expand_paths, read_raw
from .models import ServiceModel
from .principal import Principal
from .uploads import (
    DEFAULT_UPLOADS_ROOT,
    UPLOAD_URI_PREFIX,
    UploadStore,
    safe_name,
    sniff_media_type,
)

# Search limits are policy, not a wire detail: both adapters must reject the same inputs.
# They also bound the cost of one call: embed + rerank over a wide pool is not cheap.
MIN_SEARCH_K = 1
DEFAULT_SEARCH_K = 10
MAX_SEARCH_K = 50
MAX_SEARCH_CANDIDATES = 200
MAX_QUERY_CHARS = 2000
# A filter is a list of ids, so it must be bounded like every other list on the wire:
# an unbounded one becomes an unbounded SQL parameter list downstream.
MAX_FILTER_DOCUMENTS = 200
# An ingest request names paths or sources; both are lists, so both are bounded.
MAX_INGEST_ITEMS = 100
# A cited page read is a window, not a dump of the document: the caller picks the window,
# so the server bounds how many chunks one response can carry. The bound is enforced, not
# applied silently: a truncated answer would look complete while hiding text.
MAX_READ_CHUNKS = 100
# A page is bounded for the same reason every other list is (ADR-0023): a response whose
# size the caller did not choose becomes an outage waiting for a big corpus or journal.
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
# A corpus filter is a substring typed by a person, not a query language.
MAX_CORPUS_QUERY_CHARS = 200
CorpusSort = Literal["id", "title", "pages", "chunks"]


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


class PipelineInfo(ServiceModel):
    corpus: str
    corpus_version: str
    namespace: str
    index_hash: str
    pipeline_hash: str
    stages: tuple[StageInfo, ...]


class DocumentNotFound(Exception):
    """No document with that id in this namespace. The adapter answers 404."""


class IngestReport(ServiceModel):
    """What one ingest produced, in the same vocabulary as a document list row.

    `title`, `title_source`, `source_name` and `origin` are copied from the stored document,
    so a job card can name a document without asking the corpus or guessing from a uri
    (ADR-0033). `pages` is empty for a deduplicated upload that reported a stat instead.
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

    @classmethod
    def from_hit(cls, hit: Hit) -> Self:
        return cls(
            chunk_id=hit.chunk.id,
            document_id=hit.chunk.document_id,
            page_from=hit.chunk.page_from,
            page_to=hit.chunk.page_to,
            text=hit.chunk.text,
            score=hit.score,
            score_kind=hit.score_kind,
            source=hit.source,
        )


class DocumentInfo(ServiceModel):
    """One indexed document as the store sees it: the values `document_ids` accepts.

    `title` is what a client shows, `source_name` is the file it came from, and
    `title_source` says who chose the name. `heading` keeps the OCR heading even when the
    uploader overrode it, and `origin` says how the bytes entered the index (store@6).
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
        )


class DocumentPage(ServiceModel):
    """One page of the corpus, ordered by `document_id`.

    `next_after` is the `document_id` to pass as `after` for the next page; `total` is the
    whole corpus, so a client can say "1-50 of 320" without a second request or a guess.
    """

    namespace: str
    documents: tuple[DocumentInfo, ...] = ()
    total: int = 0
    next_after: str | None = None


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


class CellView(ServiceModel):
    """One table cell: text and declared spans, exactly as the store kept them."""

    text: str = ""
    rowspan: int = 1
    colspan: int = 1
    header: bool = False


class RowView(ServiceModel):
    cells: tuple[CellView, ...] = ()


class TableView(ServiceModel):
    rows: tuple[RowView, ...] = ()


class BlockView(ServiceModel):
    """A typed OCR block. `tables` is data, so a client never parses markup (ADR-0031)."""

    block_id: str
    type: str
    text: str
    bbox: tuple[float, float, float, float] | None = None
    tables: tuple[TableView, ...] = ()

    @classmethod
    def from_block(cls, block: Block) -> Self:
        bbox = block.bbox
        return cls(
            block_id=block.id,
            type=block.type,
            text=block.text,
            bbox=((bbox.x0, bbox.y0, bbox.x1, bbox.y1) if bbox is not None else None),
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
                for table in block.tables
            ),
        )


class PageView(ServiceModel):
    """One canonical page: its geometry and every block the OCR produced."""

    index: int
    width: int = 0
    height: int = 0
    blocks: tuple[BlockView, ...] = ()

    @classmethod
    def from_page(cls, page: Page) -> Self:
        return cls(
            index=page.index,
            width=page.width,
            height=page.height,
            blocks=tuple(BlockView.from_block(block) for block in page.blocks),
        )


class DocumentPages(ServiceModel):
    """The canonical document: pages, blocks and its own title, untouched by chunking.

    `pages` is empty for an unknown id (or a chunk-only document): an empty reader, not
    invented text. `title` is what a client shows; `heading` is always the OCR heading.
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
    pages: tuple[PageView, ...] = ()

    @classmethod
    def from_document(cls, namespace: str, document: Document) -> Self:
        return cls(
            namespace=namespace,
            document_id=document.id,
            source=document.source,
            source_name=document.source_name,
            content_hash=document.content_hash,
            media_type=document.media_type,
            title=document.title,
            title_source=document.title_source,
            heading=document.heading,
            origin=document.origin,
            page_count=len(document.pages),
            pages=tuple(PageView.from_page(page) for page in document.pages),
        )


class PipelineService:
    """One spec, one pipeline, one lifecycle. Close it or use it as a context manager."""

    def __init__(
        self,
        pipeline: Pipeline,
        *,
        uploads_root: str | Path = DEFAULT_UPLOADS_ROOT,
    ) -> None:
        self._pipeline = pipeline
        self._uploads = UploadStore(uploads_root)

    @classmethod
    async def open(
        cls,
        spec_path: str | Path,
        *,
        registry: Registry | None = None,
        uploads_root: str | Path = DEFAULT_UPLOADS_ROOT,
    ) -> Self:
        """Load the spec and build the pipeline; a registry is injectable for tests."""
        path = await anyio.to_thread.run_sync(_expand, Path(spec_path))
        try:
            spec = await anyio.to_thread.run_sync(load_spec, path)
        except (OSError, ValidationError, yaml.YAMLError) as exc:
            raise ConfigError(f"cannot load pipeline spec {path}: {exc}") from exc
        active = (
            registry if registry is not None else await anyio.to_thread.run_sync(_load_registry)
        )
        pipeline = await Pipeline.build(spec, active)
        return cls(pipeline, uploads_root=uploads_root)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    @property
    def namespace(self) -> str:
        return self._pipeline.namespace

    @property
    def pipeline_hash(self) -> str:
        return self._pipeline.pipeline_hash

    @property
    def index_hash(self) -> str:
        return self._pipeline.index_hash

    def describe(self) -> PipelineInfo:
        """Public identity of the pipeline: no plugin internals, no config secrets."""
        spec = self._pipeline.spec
        return PipelineInfo(
            corpus=spec.corpus,
            corpus_version=spec.corpus_version,
            namespace=self._pipeline.namespace,
            index_hash=self._pipeline.index_hash,
            pipeline_hash=self._pipeline.pipeline_hash,
            stages=tuple(
                StageInfo(port=stage.port, plugin=stage.plugin) for stage in spec.enabled_stages()
            ),
        )

    async def ingest_paths(
        self, principal: Principal, paths: Sequence[Path]
    ) -> tuple[IngestReport, ...]:
        """Ingest explicit files or directories; deterministic order, idempotent per document."""
        principal.require("ingest")
        _check_ingest_items("paths", paths)
        files = await anyio.to_thread.run_sync(expand_paths, tuple(paths))
        return tuple([await self._ingest_file(principal, path) for path in files])

    async def ingest_file(
        self,
        principal: Principal,
        path: Path,
        *,
        progress: Callable[[str], None] | None = None,
    ) -> IngestReport:
        """Ingest one already-expanded file: what a job calls per item to report progress."""
        principal.require("ingest")
        return await self._ingest_file(principal, path, progress=progress)

    async def _ingest_file(
        self,
        principal: Principal,
        path: Path,
        *,
        progress: Callable[[str], None] | None = None,
    ) -> IngestReport:
        result = await self._pipeline.ingest_document(
            await read_raw(path), origin="path", progress=progress
        )
        return IngestReport.from_result(result)

    async def stage_upload(self, principal: Principal, *, name: str, data: bytes) -> StagedUpload:
        """Check the bytes, persist them once and return the id `ingest_upload` accepts.

        The media type comes from the signature, never from the name or the declared
        content type: a `.pdf` that is a ZIP is refused before a job exists. Staging is
        separate from ingest so the upload request stays short even when OCR takes minutes
        (ADR-0033).
        """
        principal.require("ingest")
        media_type = sniff_media_type(data)
        upload_id = await self._uploads.put(data)
        return StagedUpload(
            upload_id=upload_id,
            name=safe_name(name),
            media_type=media_type,
            size=len(data),
        )

    async def ingest_upload(
        self,
        principal: Principal,
        upload_id: str,
        *,
        title: str = "",
        name: str = "",
        progress: Callable[[str], None] | None = None,
    ) -> IngestReport:
        """OCR bytes that were staged earlier; identical bytes are indexed once.

        A repeated upload of the same content returns the existing document without a
        second OCR pass or embedding call. `name` is the original file name and `title` a
        name typed by the uploader; both are data, not inferences, and the first ingest
        wins because changing a display name is not a reason to re-run OCR (ADR-0033).
        """
        principal.require("ingest")
        existing = await self._pipeline.document_by_hash(upload_id)
        if existing is not None:
            return IngestReport.from_stat(self.namespace, existing)
        data = await self._uploads.read(upload_id)
        raw = RawDoc(
            uri=f"{UPLOAD_URI_PREFIX}{upload_id}",
            data=data,
            # The bytes were checked at staging; sniffing again keeps a hand-made id honest
            # without trusting anything the caller wrote down earlier.
            media_type=sniff_media_type(data),
            content_hash=upload_id,
        )
        result = await self._pipeline.ingest_document(
            raw,
            title=title,
            source_name=safe_name(name) if name else "",
            origin="upload",
            progress=progress,
        )
        return IngestReport.from_result(result)

    async def ingest_sources(
        self, principal: Principal, uris: Sequence[str]
    ) -> tuple[IngestReport, ...]:
        """Ingest named connector sources; `uri` is the value `SourceInfo` advertises."""
        principal.require("ingest")
        _check_ingest_items("sources", uris)
        return tuple([await self.ingest_source(principal, uri) for uri in uris])

    async def sources(self, principal: Principal) -> SourcesView:
        """What the connector discovers, and which of it the index already holds.

        The join is by uri: "this address is indexed" is a fact a list can answer without
        reading a single file, which is why opening the ingest screen is cheap even when
        the connector is remote. `POST /sources/scan` answers the byte-level question and
        is the explicit, expensive action (ADR-0033).
        """
        principal.require("ingest")
        refs = await self._pipeline.sources()
        indexed = _indexed_by_source(await self._pipeline.document_stats())
        stage = self._pipeline.spec.stage("connector")
        root = "" if stage is None else stage.config.get("root")
        return SourcesView(
            sources=tuple(_source_info(ref, indexed.get(ref.uri)) for ref in refs),
            connector="" if stage is None else stage.plugin,
            location=root if isinstance(root, str) else "",
        )

    async def ingest_source(
        self,
        principal: Principal,
        uri: str,
        *,
        progress: Callable[[str], None] | None = None,
    ) -> IngestReport:
        """Ingest one discovered source; idempotent per document id.

        A uri is the connector's identity for a source: after a successful ingest, any
        other document the connector previously produced for this uri is stale and is
        removed, so a changed file never leaves two searchable versions (ADR-0033).
        """
        principal.require("ingest")
        result = await self._pipeline.ingest_document(
            SourceRef(uri=uri), origin="connector", progress=progress
        )
        report = IngestReport.from_result(result)
        await self._retire_superseded(uri, report.document_id)
        return report

    async def ingest_corpus(self, principal: Principal) -> tuple[IngestReport, ...]:
        """Ingest everything the connector discovers.

        An empty corpus is a configuration mistake, not a no-op: the operator asked for an
        index and the pipeline has nothing to index.
        """
        principal.require("ingest")
        view = await self.sources(principal)
        if not view.sources:
            raise ConfigError("connector found no sources")
        return tuple([await self.ingest_source(principal, source.uri) for source in view.sources])

    async def delete_document(self, principal: Principal, document_id: str) -> DeleteReport:
        """Remove a document from search and from the canonical store.

        A hard delete, not a tombstone: the index is the only copy of the OCR result, and
        keeping a hidden row would keep its text in every backup. Citations already written
        to a session keep their stored snippet, so an old answer still shows what it cited;
        the reader for this id becomes empty (ADR-0033).
        """
        principal.require("ingest")
        if not document_id:
            raise ConfigError("document_id is empty")
        if await self._pipeline.document(document_id) is None:
            raise DocumentNotFound(f"document {document_id!r} not found")
        chunks = await self._pipeline.delete_document(document_id)
        return DeleteReport(namespace=self.namespace, document_id=document_id, chunks=chunks)

    async def scan_sources(self, principal: Principal) -> ScanReport:
        """Compare what the connector offers with what the index holds; change nothing.

        A source is `unchanged` when its bytes are already indexed, `changed` when the uri
        is indexed with other bytes, and `added` when neither holds. `missing` is a
        connector document whose uri discovery no longer offers, excluding an id that also
        appears above: a renamed file is one document, not a deletion (ADR-0033).

        `changed` looks at every document with that uri, not only connector ones: the list
        of a legacy index predates `origin`, and "this address is indexed" is a fact about
        the address. Only `missing` is scoped to `origin = "connector"`, because that is
        the group a client offers to delete.
        """
        principal.require("ingest")
        refs = await self._pipeline.sources()
        indexed = _indexed_by_source(await self._pipeline.document_stats())
        discovered = {ref.uri for ref in refs}
        added: list[SourceChange] = []
        changed: list[SourceChange] = []
        unchanged: list[SourceChange] = []
        for ref in refs:
            by_hash = await self._pipeline.document_by_hash(await self._pipeline.source_hash(ref))
            if by_hash is not None:
                unchanged.append(
                    SourceChange(uri=ref.uri, state="unchanged", document_id=by_hash.document_id)
                )
                continue
            stale = indexed.get(ref.uri)
            if stale is None:
                added.append(SourceChange(uri=ref.uri, state="added"))
            else:
                changed.append(
                    SourceChange(uri=ref.uri, state="changed", document_id=stale.document_id)
                )
        live_ids = {change.document_id for change in (*changed, *unchanged) if change.document_id}
        missing = tuple(
            SourceChange(uri=stat.source, state="missing", document_id=stat.document_id)
            for stat in sorted(indexed.values(), key=lambda item: item.source)
            if stat.origin == "connector"
            and stat.source not in discovered
            and stat.document_id not in live_ids
        )
        return ScanReport(
            namespace=self.namespace,
            added=tuple(added),
            changed=tuple(changed),
            unchanged=tuple(unchanged),
            missing=missing,
            scanned_at=datetime.now(UTC),
        )

    async def _retire_superseded(self, uri: str, keep_document_id: str) -> int:
        """Delete connector documents for `uri` that the ingest just replaced.

        A new OCR run can mint a new document id, leaving the old row searchable under the
        same uri. Deletion happens only after the new document is written, so a failed
        ingest never removes the previous version (ADR-0033).
        """
        stats = await self._pipeline.document_stats()
        stale = [
            stat.document_id
            for stat in stats
            if stat.origin == "connector"
            and stat.source == uri
            and stat.document_id != keep_document_id
        ]
        removed = 0
        for document_id in stale:
            removed += await self._pipeline.delete_document(document_id)
        return removed

    async def document_page(
        self,
        principal: Principal,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        after: str | None = None,
        q: str | None = None,
        sort: CorpusSort = "id",
    ) -> DocumentPage:
        """Indexed documents, keyset-paginated: the source of values for `document_ids`.

        `search` is the read-corpus scope: listing ids and chunk counts reveals the
        corpus, just as ranked chunks do, so the two belong to one privilege. The cursor
        is a `document_id`, like the sessions page uses a `session_id`: a document
        ingested between two requests cannot shift an item across a page boundary.

        `q` and `sort` are applied before the cursor, so `total`, the pages and the search
        describe one set. Filtering on the client over the first page silently hid the
        rest of a large corpus.
        """
        principal.require("search")
        _check_range("limit", limit, 1, MAX_PAGE_SIZE)
        if q is not None and len(q) > MAX_CORPUS_QUERY_CHARS:
            raise ConfigError(f"q must be at most {MAX_CORPUS_QUERY_CHARS} characters")
        stats = list(await self._pipeline.document_stats())
        needle = (q or "").strip().casefold()
        if needle:
            stats = [
                stat
                for stat in stats
                if needle
                in " ".join((stat.title, stat.source_name, stat.source, stat.heading)).casefold()
            ]
        if sort == "title":
            stats.sort(key=lambda stat: (_corpus_name(stat).casefold(), stat.document_id))
        elif sort == "pages":
            stats.sort(
                key=lambda stat: (
                    -(stat.page_to - stat.page_from),
                    _corpus_name(stat).casefold(),
                    stat.document_id,
                )
            )
        elif sort == "chunks":
            stats.sort(
                key=lambda stat: (-stat.chunks, _corpus_name(stat).casefold(), stat.document_id)
            )
        total = len(stats)
        if after is not None:
            position = next(
                (index for index, stat in enumerate(stats) if stat.document_id == after), None
            )
            if position is None:
                raise ConfigError(f"unknown document cursor {after!r}")
            stats = stats[position + 1 :]
        page = stats[:limit]
        return DocumentPage(
            namespace=self.namespace,
            documents=tuple(DocumentInfo.from_stat(stat) for stat in page),
            total=total,
            next_after=page[-1].document_id if len(stats) > len(page) else None,
        )

    async def document_chunks(
        self,
        principal: Principal,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentChunks:
        """The evidence behind a citation: a document's chunks, optionally a page window.

        `search` is the read-corpus scope: a window is the same text the filter already
        exposes. The window is chosen by the caller, so a read wider than
        `MAX_READ_CHUNKS` is refused with a hint to narrow it - a silently truncated
        page would look complete while hiding text.
        """
        principal.require("search")
        if not document_id:
            raise ConfigError("document_id is empty")
        _check_page("page_from", page_from)
        _check_page("page_to", page_to)
        if page_from is not None and page_to is not None and page_to < page_from:
            raise ConfigError("page_to must be >= page_from")
        window = await self._pipeline.document_chunks(
            document_id, page_from=page_from, page_to=page_to
        )
        if len(window.chunks) > MAX_READ_CHUNKS:
            raise ConfigError(
                f"window has {len(window.chunks)} chunks, at most {MAX_READ_CHUNKS}: "
                "narrow page_from/page_to"
            )
        return DocumentChunks(
            namespace=self.namespace,
            document_id=window.document_id,
            source=window.source,
            chunks=tuple(DocumentChunk.from_chunk(chunk) for chunk in window.chunks),
        )

    async def document_pages(
        self,
        principal: Principal,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentPages:
        """The canonical document: pages and typed blocks, not chunk windows.

        Chunks overlap and cut tables; a reader wants the document as OCR saw it. The
        window is the same zero-based, inclusive range `document_chunks` accepts, so a
        citation link keeps working after the switch (ADR-0031). An unknown document is an
        empty `pages`, exactly like an empty chunk window.
        """
        principal.require("search")
        if not document_id:
            raise ConfigError("document_id is empty")
        _check_page("page_from", page_from)
        _check_page("page_to", page_to)
        if page_from is not None and page_to is not None and page_to < page_from:
            raise ConfigError("page_to must be >= page_from")
        document = await self._pipeline.document(document_id)
        if document is None:
            return DocumentPages(namespace=self.namespace, document_id=document_id)
        pages = tuple(
            PageView.from_page(page)
            for page in document.pages
            if (page_from is None or page.index >= page_from)
            and (page_to is None or page.index <= page_to)
        )
        return DocumentPages(
            namespace=self.namespace,
            document_id=document.id,
            source=document.source,
            source_name=document.source_name,
            content_hash=document.content_hash,
            media_type=document.media_type,
            title=document.title,
            title_source=document.title_source,
            heading=document.heading,
            origin=document.origin,
            page_count=len(document.pages),
            pages=pages,
        )

    async def search(
        self,
        principal: Principal,
        query: str,
        *,
        k: int = DEFAULT_SEARCH_K,
        candidates: int | None = None,
        max_per_document: int | None = None,
        flt: StoreFilter | None = None,
    ) -> tuple[SearchHit, ...]:
        """Ranked chunks without an answerer: the retrieval `ask` performs, then `k` of it.

        `candidates` widens the pool a reranker sees before the result is cut to `k`, so a
        chunk that dense retrieval ranks below `k` can still surface - the same split the
        agentic answerer uses. `max_per_document` trades redundancy for coverage: a page
        that produced ten adjacent chunks should not fill the whole window.

        The window is a per-call knob (`retrieve.k` in the spec is the default for `ask`),
        which is why the limits are checked here and not in an adapter.
        """
        principal.require("search")
        check_query(query)
        check_filter(flt)
        _check_range("k", k, MIN_SEARCH_K, MAX_SEARCH_K)
        pool = k if candidates is None else max(k, candidates)
        _check_range("candidates", pool, MIN_SEARCH_K, MAX_SEARCH_CANDIDATES)
        if max_per_document is not None:
            _check_range("max_per_document", max_per_document, 1, MAX_SEARCH_K)
        hits = await self._pipeline.retrieve(query, k=pool, flt=flt)
        kept = dedupe_by_document(hits, max_per_document) if max_per_document else list(hits)
        return tuple(SearchHit.from_hit(hit) for hit in kept[:k])

    async def ask(
        self,
        principal: Principal,
        query: str,
        *,
        k: int | None = None,
        candidates: int | None = None,
        max_per_document: int | None = None,
        flt: StoreFilter | None = None,
        history: Sequence[Turn] = (),
    ) -> Answer:
        """Answer with the same retrieval knobs `/search` exposes.

        `k=None` keeps the spec's `retrieve.k`, so the default does not move; a caller
        that names a window gets exactly what `search` would have returned for it.
        """
        principal.require("ask")
        check_query(query)
        check_filter(flt)
        check_window(k, candidates)
        if max_per_document is not None:
            _check_range("max_per_document", max_per_document, 1, MAX_SEARCH_K)
        return await self._pipeline.ask(
            query,
            flt,
            k=k,
            candidates=candidates,
            max_per_document=max_per_document,
            history=history,
        )

    async def aclose(self) -> None:
        await self._pipeline.aclose()


def check_query(query: str) -> None:
    """One policy for every adapter: blank and oversized queries fail before any work."""
    if not query.strip():
        raise ConfigError("query is empty")
    if len(query) > MAX_QUERY_CHARS:
        raise ConfigError(f"query is longer than {MAX_QUERY_CHARS} characters")


def check_filter(flt: StoreFilter | None) -> None:
    if flt is not None and len(flt.document_ids) > MAX_FILTER_DOCUMENTS:
        raise ConfigError(f"at most {MAX_FILTER_DOCUMENTS} document ids per filter")


def check_window(k: int | None, candidates: int | None) -> None:
    """Retrieval knobs are policy: adapters and use cases must reject the same numbers."""
    if k is not None:
        _check_range("k", k, MIN_SEARCH_K, MAX_SEARCH_K)
    if candidates is not None:
        _check_range("candidates", candidates, MIN_SEARCH_K, MAX_SEARCH_CANDIDATES)


def _check_ingest_items(name: str, items: Sequence[object]) -> None:
    if len(items) > MAX_INGEST_ITEMS:
        raise ConfigError(f"at most {MAX_INGEST_ITEMS} {name} per ingest")


def _check_range(name: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ConfigError(f"{name} must be {low}..{high}")


def _check_page(name: str, value: int | None) -> None:
    """Pages are zero-based; a huge number is harmless (it selects nothing), a negative one
    is a caller bug, not an empty window."""
    if value is not None and value < 0:
        raise ConfigError(f"{name} must be >= 0")


def _source_info(ref: SourceRef, stat: DocumentStat | None) -> SourceInfo:
    """One list row: the address, its stored document, and the discovery size.

    A connector that reports no size yields `0`, never a guess from the uri or a file name.
    """
    if stat is None:
        return SourceInfo(uri=ref.uri, size=_size_of(ref))
    return SourceInfo(
        uri=ref.uri,
        document_id=stat.document_id,
        title=stat.title,
        pages=stat.page_to - stat.page_from + 1,
        chunks=stat.chunks,
        size=_size_of(ref),
    )


def _size_of(ref: SourceRef) -> int:
    """Discovery size in bytes; a value that is not a non-negative integer is unknown."""
    try:
        size = int(ref.attrs.get("size", ""))
    except (TypeError, ValueError):
        return 0
    return size if size >= 0 else 0


def _indexed_by_source(stats: Sequence[DocumentStat]) -> dict[str, DocumentStat]:
    """One document per source uri: the address the index answers for.

    A uri normally has one document; a supersede in flight may briefly have two, so the
    first the store returns wins and both the source list and the scan agree on it.
    Documents without a source (an upload is addressed by hash) are not connector entries
    and have no place in this map.
    """
    by_source: dict[str, DocumentStat] = {}
    for stat in stats:
        if stat.source:
            by_source.setdefault(stat.source, stat)
    return by_source


def _expand(path: Path) -> Path:
    return path.expanduser()


def _load_registry() -> Registry:
    registry = Registry()
    registry.load()
    return registry


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_SEARCH_K",
    "MAX_FILTER_DOCUMENTS",
    "MAX_INGEST_ITEMS",
    "MAX_PAGE_SIZE",
    "MAX_QUERY_CHARS",
    "MAX_READ_CHUNKS",
    "MAX_SEARCH_CANDIDATES",
    "MAX_SEARCH_K",
    "MIN_SEARCH_K",
    "DeleteReport",
    "DocumentChunk",
    "DocumentChunks",
    "DocumentInfo",
    "DocumentNotFound",
    "DocumentPage",
    "DocumentPages",
    "IngestReport",
    "PipelineInfo",
    "PipelineService",
    "ScanReport",
    "ScanState",
    "ServiceModel",
    "SourceChange",
    "SourceInfo",
    "StageInfo",
    "StagedUpload",
]
