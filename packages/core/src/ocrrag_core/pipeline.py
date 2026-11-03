"""Pipeline orchestration: stages from a spec, strict capabilities, budgets, tracing.

Deliberately no branching on plugin names, no `if agentic:`. Agentic RAG is an answerer
plugin that loops over `deps["search"]`; the core only enforces budgets and provenance.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, Self, TypeVar, overload
from urllib.parse import unquote

import anyio

from .blocks import refine_types
from .corrections import (
    PageVersion,
    apply_page_versions,
    corrected_pages,
    keep_corrected_pages,
    stale_pages,
)
from .errors import (
    CapabilityMismatch,
    ConfigError,
    ContextFailed,
    DeadlineExceeded,
    EmbedFailed,
    OcrFailed,
    OcrRagError,
    TransientError,
)
from .fusion import reciprocal_rank_fusion
from .packing import pack
from .ports import (
    Answerer,
    Chunker,
    Connector,
    Contextualizer,
    Embedder,
    LexicalIndex,
    MultiSearchFn,
    OcrEngine,
    Plugin,
    Reranker,
    Retriever,
    SearchFn,
    Store,
)
from .registry import Registry
from .rules import check_rules
from .snippet import citation_snippet
from .spec import PipelineSpec, StageRef, load_spec
from .stage_kinds import INDEX_PORTS, STAGE_KINDS, validate_structure
from .tables import attach_tables
from .titles import resolve_title
from .tracing import NULL_TRACER, Tracer
from .types import (
    AgentStep,
    Answer,
    AnswerCompleted,
    AnswerOptions,
    BBox,
    Block,
    Chunk,
    ChunkVec,
    Citation,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    EscalationInfo,
    Hit,
    HitsFound,
    IngestResult,
    Page,
    PriorAttempt,
    ProgressEvent,
    ProgressSink,
    RawDoc,
    RetrievalRequest,
    SourceKind,
    SourceRef,
    StepStarted,
    StoreFilter,
    Turn,
)

log = logging.getLogger(__name__)
T = TypeVar("T")


class Pipeline:
    def __init__(
        self,
        spec: PipelineSpec,
        parts: Mapping[str, Plugin] | None = None,
        *,
        tracer: Tracer = NULL_TRACER,
    ) -> None:
        self.spec = spec
        self._parts: dict[str, Plugin] = dict(parts or {})
        # Escalation answerers by stage id. Kept apart from `_parts`, which stays keyed by
        # port: every rule and use case above asks for "the" answerer, and only `ask()`
        # knows about a second one.
        self._escalations: dict[str, Answerer] = {}
        self._tracer = tracer
        # Runtime identity: every stage and option, for diagnostics and provenance.
        self.pipeline_hash = hash_spec(spec)
        # Index identity: only what changes the stored bytes. Changing an answerer must
        # not orphan an index, so it stays out of the namespace.
        self.index_hash = index_hash(spec)
        self.namespace = derive_namespace(spec, self._parts, self.index_hash)

    # --- construction ------------------------------------------------------

    @classmethod
    async def build(
        cls,
        spec: PipelineSpec,
        registry: Registry,
        *,
        tracer: Tracer = NULL_TRACER,
    ) -> Self:
        validate_structure(spec)
        created: dict[str, Plugin] = {}
        try:
            for stage in spec.enabled_stages():
                created[_stage_key(spec, stage)] = registry.create(stage.port, stage.plugin)

            check_rules(spec, created, phase="before_setup")

            pipeline = cls(spec, tracer=tracer)
            for stage in spec.enabled_stages():
                key = _stage_key(spec, stage)
                plugin = created[key]
                deps: dict[str, Any] = dict(pipeline._parts)
                for injected in STAGE_KINDS[stage.port].injects:
                    if injected == "search":
                        deps["search"] = make_search(pipeline)
                    elif injected == "search_many":
                        deps["search_many"] = make_multi_search(pipeline)
                settings = plugin.settings_model.model_validate(stage.config)
                await plugin.setup(settings, MappingProxyType(deps))
                pipeline._parts[key] = plugin
                if STAGE_KINDS[stage.port].chained and key != stage.port:
                    if not isinstance(plugin, Answerer):
                        raise ConfigError(f"answerer:{stage.id} does not implement Answerer")
                    pipeline._escalations[stage.id] = plugin
            # Rules that need values produced by setup(), e.g. a store's dim.
            check_rules(spec, pipeline._parts, phase="after_setup")
            pipeline.namespace = derive_namespace(spec, pipeline._parts, pipeline.index_hash)
            return pipeline
        except BaseException:
            # `created` owns every plugin, including the one whose setup raised and the
            # ones never reached. Shield the cleanup so cancellation cannot leak them.
            with anyio.CancelScope(shield=True):
                try:
                    await _aclose_all(created)
                except Exception:
                    log.exception("failed to close plugins after a build error")
            raise

    @classmethod
    async def from_yaml(
        cls, path: str | Path, registry: Registry, *, tracer: Tracer = NULL_TRACER
    ) -> Self:
        return await cls.build(load_spec(path), registry, tracer=tracer)

    # --- use cases ---------------------------------------------------------

    async def sources(self) -> tuple[SourceRef, ...]:
        """Enumerate the corpus the connector was configured with.

        Discovery belongs to the connector: only it knows where the corpus lives and
        which files it accepts. The core owns the budget, deduplicates by uri and sorts,
        so a caller never depends on a plugin's iteration order.
        """
        connector = self._need("connector")
        with self._tracer.span("pipeline.sources", {"namespace": self.namespace}):
            refs = await self._stage(
                "connector", "discover", lambda: _collect(connector.discover())
            )
        unique: dict[str, SourceRef] = {}
        for ref in refs:
            if not ref.uri:
                raise ConfigError("connector returned a source without a uri")
            unique.setdefault(ref.uri, ref)
        return tuple(unique[uri] for uri in sorted(unique))

    async def ingest(self, source: SourceRef | RawDoc) -> Document:
        return (await self.ingest_document(source)).document

    async def ingest_document(
        self,
        source: SourceRef | RawDoc,
        *,
        title: str = "",
        source_name: str = "",
        origin: SourceKind = "",
        progress: Callable[[str], None] | None = None,
        versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
        keep_corrected: Document | None = None,
    ) -> IngestResult:
        """Fetch (if needed), OCR, chunk, embed, atomically index. Idempotent per doc id.

        `title` is a name supplied by the uploader. An explicit name wins over the OCR
        heading, but the heading is still stored, and a value that is not a title is
        ignored rather than repaired (ADR-0033). `source_name` is the original file name
        an adapter already knows (an upload has no path to derive it from). `origin`
        records how the document entered the index so a connector scan can tell an upload
        from a deleted file.

        `progress` hears the stage about to run (`ocr`, `chunking`, `contextualizer`,
        `embedding`, `indexing`); a stage that is not configured is never announced. The
        callback is synchronous and runs before the work, so a long OCR is reported as
        "ocr" rather than as a stalled counter. It is a method parameter, not a port:
        the contract of the plugins does not change.

        `versions_for` answers "which pages of this document did a human correct?"
        (ADR-0044). It is called with the id the document turns out to have, which is not
        known before OCR or a connector fetch, and the answers replace what OCR read before
        the chunker sees it. The skipped pages are announced on the `ocr` step rather than
        swallowed: a re-recognition that overwrote a person's work silently is worse than
        one that refused. Applying them here, on the same path as a fresh ingest, is what
        keeps "corrected" from meaning "corrected until the next scan".

        `keep_corrected` is the store's current reading, and passing it turns this call into
        a re-read: the engine still reads every page, but a page a person corrected keeps the
        machine page it already had (ADR-0044, clause 18). That is the only way to honour
        "a re-read must not touch a human's page" when the engine answers for the whole
        document, and it is also what keeps those corrections applicable — their fingerprint
        was written over exactly that page.
        """

        def report(stage: str) -> None:
            if progress is not None:
                progress(stage)

        with self._tracer.span("pipeline.ingest", {"namespace": self.namespace}):
            if isinstance(source, RawDoc):
                raw = source
            else:
                connector = self._need("connector")
                raw = await self._stage("connector", "fetch", lambda: connector.fetch(source))

            if not raw.content_hash:
                raw = raw.model_copy(update={"content_hash": _sha256(raw.data)})

            ocr = self._need("ocr")
            report("ocr")
            doc = await self._stage("ocr", "to_document", lambda: ocr.to_document(raw))
            if not doc.id:
                doc = doc.model_copy(update={"id": raw.content_hash[:16]})
            # Canonical metadata belongs to the document, not to the chunk rows: the hash
            # proves which bytes produced this text, the name is what a human reads, and
            # the media type is how a client knows it is looking at a scan (ADR-0031).
            updates: dict[str, str] = {}
            if not doc.content_hash:
                updates["content_hash"] = raw.content_hash
            if not doc.source_name:
                updates["source_name"] = source_name or _name_from_uri(doc.source or raw.uri)
            if not doc.media_type:
                updates["media_type"] = raw.media_type
            if origin:
                updates["origin"] = origin
            if updates:
                doc = doc.model_copy(update=updates)
            # Both are the project's reading of what OCR returned, not a second opinion on
            # the text: tables are parsed out of the block that carries them, and a running
            # line that holds nothing but a number is the page's number (ADR-0054).
            doc = refine_types(attach_tables(doc))
            versions = () if versions_for is None else tuple(versions_for(doc.id))
            kept: tuple[int, ...] = ()
            if versions and keep_corrected is not None:
                doc, kept = keep_corrected_pages(doc, keep_corrected, versions)
                if kept:
                    # Said instead of "исправлены человеком": the page was not re-applied to
                    # a new reading, it was never re-read, and one line is enough for it.
                    report(f"ocr: {len(kept)} страниц оставлены как есть — исправлены человеком")
            if versions:
                taken = corrected_pages(versions) & {page.index for page in doc.pages}
                skipped = sorted(taken - set(kept))
                if skipped:
                    report(f"ocr: {len(skipped)} страниц исправлены человеком")
                # A page that has been re-recognised into something else is not the page a
                # person corrected: say how many corrections were left out instead of
                # pasting them over text they were never written for.
                stale = stale_pages(doc, versions)
                if stale:
                    report(f"ocr: {len(stale)} правок не применены — страница изменилась")
            # `machine` is what OCR read, `doc` is what a reader should see. The store keeps
            # the machine's reading and the correction lives beside it as a version: writing
            # the human pages into the store would make them the document's own text, and
            # «вернуть машинную разметку» would then have nothing to return to.
            machine = doc
            doc = apply_page_versions(doc, versions) if versions else doc
            chosen, title_source, heading = resolve_title(doc.pages, title)
            if not chosen and doc.title:
                # An engine may name the document directly instead of emitting a `title`
                # block: that name is still OCR provenance, and it is also its heading.
                chosen, title_source = doc.title, "ocr"
                heading = heading or doc.heading or doc.title
            if chosen:
                update = {
                    "title": chosen,
                    "title_source": title_source,
                    "heading": heading or doc.heading,
                }
                doc, machine = doc.model_copy(update=update), machine.model_copy(update=update)

            chunks = await self._index(doc, report, persist=machine)
            return IngestResult(
                document=doc,
                chunks=tuple(chunks),
                namespace=self.namespace,
                kept_pages=kept,
            )

    async def _index(
        self,
        doc: Document,
        report: Callable[[str], None],
        *,
        persist: Document | None = None,
    ) -> list[Chunk]:
        """Chunk, embed and replace one document's chunks: the tail every write shares.

        `doc` is read; `persist` is remembered. They differ exactly when a person corrected a
        page: the chunks are built from the corrected text, and the document the store keeps
        is the machine's reading, because a correction must stay reversible.
        """
        document = doc if persist is None else persist
        opts = self.spec.options
        chunker = self._need("chunker")
        report("chunking")
        chunks = await self._stage("chunker", "chunk", lambda: chunker.chunk(doc, opts.chunk))

        contextualizer = self._parts.get("contextualizer")
        if contextualizer is not None:
            if not isinstance(contextualizer, Contextualizer):
                raise ConfigError("contextualizer stage does not implement Contextualizer")
            report("contextualizer")
            enriched = await self._stage(
                "contextualizer",
                "contextualize",
                lambda: contextualizer.contextualize(doc, chunks),
            )
            _require_same_chunks(chunks, enriched)
            chunks = enriched

        embedder = self._need("embedder")
        report("embedding")
        vectors = await self._stage(
            "embedder",
            "embed",
            lambda: embedder.embed([c.text for c in chunks], opts.embed, kind="document"),
        )
        if len(vectors) != len(chunks):
            raise EmbedFailed(f"embedder returned {len(vectors)} vectors for {len(chunks)} chunks")

        items = [
            ChunkVec(chunk=chunk, embedding=vec) for chunk, vec in zip(chunks, vectors, strict=True)
        ]
        store = self._need("store")
        report("indexing")
        await self._stage(
            "store",
            "replace_document",
            lambda: store.replace_document(
                self.namespace, doc.id, items, source=doc.source, document=document
            ),
        )
        return chunks

    async def reindex_document(
        self,
        document_id: str,
        *,
        versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> int:
        """Rebuild one stored document's chunks without re-reading its bytes.

        A correction edits the page, and the page is already the document the store holds;
        what lags behind is the chunk rows. Re-running OCR to fix a line would be absurd —
        and for an upload impossible, because the same file hashes to a document that is
        already indexed and the upload short-circuits. So the page is chunked again from
        what the store has, with the human pages replaced by `versions_for` the same way an
        ingest does it, and the chunks are replaced atomically.

        Returns the number of chunks written. A document that is not in the store is
        `ConfigError`: there is nothing to rebuild from.
        """

        def report(stage: str) -> None:
            if progress is not None:
                progress(stage)

        document = await self.document(document_id)
        if document is None:
            raise ConfigError(f"document {document_id!r} is not in the store")
        versions = () if versions_for is None else tuple(versions_for(document.id))
        corrected = apply_page_versions(document, versions) if versions else document
        with self._tracer.span("pipeline.reindex", {"namespace": self.namespace}):
            # `document` is what the store keeps — the machine's reading — and `corrected` is
            # what the chunks are built from. Writing the human page back into the document
            # would make the correction irreversible, which is the one thing it must not be.
            chunks = await self._index(corrected, report, persist=document)
        return len(chunks)

    async def reread_page(
        self,
        document_id: str,
        index: int,
        image: bytes,
        *,
        uri: str = "",
        versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> IngestResult:
        """Read one page again and replace only that page's machine reading (ADR-0044).

        The reason to do this at all is that a whole document is a bad unit for a repair: a
        page the engine mangled into one block is fixed by reading that page, not by paying
        for 167 more OCR calls. The crop-free raster comes from the caller, because rendering
        is the service's job and the pipeline already knows how to read one image.

        Geometry stays: a page's width and height are the page's, and a block read from a
        raster rendered at another size would carry boxes in the wrong frame. Only the
        blocks and the order are the machine's to replace.

        Human pages are re-applied through `versions_for` exactly as on any write path, so a
        correction elsewhere in the document survives this. The page being re-read is usually
        the one with no version — the service refuses a page a person corrected, because
        replacing the machine page under a version would invalidate it.
        """

        def report(stage: str) -> None:
            if progress is not None:
                progress(stage)

        previous = await self.document(document_id)
        if previous is None:
            raise ConfigError(f"document {document_id!r} is not in the store")
        pages = {page.index: page for page in previous.pages}
        if index not in pages:
            raise ConfigError(f"document {document_id!r} has no page {index}")
        reading = await self.recognize_page(image, uri=uri or f"{document_id}:p{index}")
        replaced = pages[index].model_copy(
            update={"blocks": _in_page_units(reading, pages[index]), "ordered": False}
        )
        machine = previous.model_copy(
            update={
                "pages": tuple(replaced if page.index == index else page for page in previous.pages)
            }
        )
        versions = () if versions_for is None else tuple(versions_for(previous.id))
        doc = apply_page_versions(machine, versions) if versions else machine
        with self._tracer.span("pipeline.reread_page", {"namespace": self.namespace}):
            # `machine` is the new reading and what the store keeps; `doc` is what a reader
            # sees. Writing the corrected page into the store would make the correction the
            # document's own text, and «вернуть машинную разметку» would have nothing to
            # return to — the same rule every other write on this path obeys.
            chunks = await self._index(doc, report, persist=machine)
        return IngestResult(document=doc, chunks=tuple(chunks), namespace=self.namespace)

    async def recognize_page(self, image: bytes, *, uri: str = "region.png") -> Page:
        """Run one raster through the OCR stage and return the page it read.

        A rectangle of a page is a page with a different frame: the engine is asked about the
        crop and knows nothing about where it came from, so the caller puts the blocks back.
        This is why region OCR needs no new port method — a crop is a document whose page
        happens to be small.
        """
        ocr = self._need("ocr")
        raw = RawDoc(uri=uri, data=image, media_type="image/png")
        doc = await self._stage("ocr", "to_document", lambda: ocr.to_document(raw))
        if not doc.pages:
            raise OcrFailed("OCR returned no pages for the region")
        return doc.pages[0]

    async def document_stats(self) -> tuple[DocumentStat, ...]:
        """What this pipeline's namespace currently holds, one entry per document.

        The store owns the answer (ADR-0024); the pipeline only supplies the namespace it
        derived, so a caller cannot list another corpus by guessing an id.
        """
        store = self._need("store")
        with self._tracer.span("pipeline.document_stats", {"namespace": self.namespace}):
            return await self._stage(
                "store", "document_stats", lambda: store.document_stats(self.namespace)
            )

    async def document_by_hash(self, content_hash: str) -> DocumentStat | None:
        """The indexed document for these bytes, if this namespace already has them.

        Upload uses it to skip OCR and embedding when the same file arrives twice; the
        hash is the identity, so the comparison is exact (ADR-0033).
        """
        if not content_hash:
            return None
        store = self._need("store")
        with self._tracer.span("pipeline.document_by_hash", {"namespace": self.namespace}):
            return await self._stage(
                "store",
                "document_by_hash",
                lambda: store.document_by_hash(self.namespace, content_hash),
            )

    async def update_document_meta(
        self,
        document_id: str,
        *,
        title: str | None = None,
        attrs: Mapping[str, str] | None = None,
    ) -> DocumentStat | None:
        """Rename and tag one document without re-reading its bytes (store@7).

        The namespace is the pipeline's own, so a caller cannot edit another corpus by
        guessing an id. `None` means this namespace does not hold the document; the
        store contract spells out the rename and tag rules (ADR-0036).
        """
        if not document_id:
            raise ConfigError("document_id is empty")
        store = self._need("store")
        with self._tracer.span("pipeline.update_document_meta", {"namespace": self.namespace}):
            return await self._stage(
                "store",
                "update_document_meta",
                lambda: store.update_document_meta(
                    self.namespace, document_id, title=title, attrs=attrs
                ),
            )

    async def delete_document(self, document_id: str) -> int:
        """Remove a document from the index and from the canonical store.

        Citations already recorded in a session keep their stored snippet; the reader for
        a removed document has no pages and says so. Scoped by the pipeline's namespace,
        like every other read and write here.
        """
        if not document_id:
            raise ConfigError("document_id is empty")
        store = self._need("store")
        with self._tracer.span("pipeline.delete_document", {"namespace": self.namespace}):
            return await self._stage(
                "store",
                "delete_document",
                lambda: store.delete_document(self.namespace, document_id),
            )

    async def fetch_raw(self, source: SourceRef) -> RawDoc:
        """The connector's bytes for a source, without OCR or indexing.

        A viewer needs the original file behind an indexed document; the connector owns
        the address, so the core exposes the fetch as a use case instead of letting an
        adapter reach into a plugin (ARCH007). Budgets and tracing apply as on ingest.
        """
        connector = self._need("connector")
        with self._tracer.span("pipeline.fetch_raw", {"namespace": self.namespace}):
            return await self._stage("connector", "fetch", lambda: connector.fetch(source))

    async def source_hash(self, source: SourceRef) -> str:
        """Hash the bytes a connector would fetch, without OCR or indexing them.

        A scan needs identity only: fetching is the connector's job, and hashing here
        keeps the comparison independent of a plugin's own ref attrs.
        """
        connector = self._need("connector")
        with self._tracer.span("pipeline.source_hash", {"namespace": self.namespace}):
            raw = await self._stage("connector", "fetch", lambda: connector.fetch(source))
        return raw.content_hash or _sha256(raw.data)

    async def document_chunks(
        self,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentChunks:
        """One document's chunks, optionally a page window: the evidence behind a citation.

        The store owns what it holds (ADR-0024), so a read is a store capability and not a
        cache of ingest output. Scope and window bounds are the caller's policy.
        """
        store = self._need("store")
        with self._tracer.span("pipeline.document_chunks", {"namespace": self.namespace}):
            return await self._stage(
                "store",
                "chunks",
                lambda: store.chunks(
                    self.namespace, document_id, page_from=page_from, page_to=page_to
                ),
            )

    async def document(self, document_id: str) -> Document | None:
        """The canonical document, or None when the store has no pages for it.

        The store owns what it holds (ADR-0024); this is the read side of ingest that a
        reader needs, and it is deliberately not derived from chunks: overlap and table
        cuts are chunking artefacts, not document content (ADR-0031).
        """
        store = self._need("store")
        with self._tracer.span("pipeline.document", {"namespace": self.namespace}):
            return await self._stage(
                "store", "document", lambda: store.document(self.namespace, document_id)
            )

    async def retrieve(
        self,
        query: str,
        *,
        k: int | None = None,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        """Embed -> dense/hybrid search -> optional rerank. Public for eval and debugging."""
        opts = self.spec.options
        embedder = self._need("embedder")
        vectors = await self._stage(
            "embedder", "embed", lambda: embedder.embed([query], opts.embed, kind="query")
        )
        if len(vectors) != 1:
            raise EmbedFailed(f"embedder returned {len(vectors)} vectors for one query")
        vec = vectors[0]
        wanted = k or opts.retrieve.k
        hits = await self._search_vec(query, vec, wanted, flt)
        return await self._rerank(query, hits)

    async def retrieve_many(
        self,
        queries: Sequence[str],
        *,
        k: int | None = None,
        flt: StoreFilter | None = None,
        anchor: str | None = None,
        exclude: Collection[str] = (),
    ) -> list[Hit]:
        """Several reformulations, one ranked list: RRF fuses, the anchor reranks.

        Each query widens the pool on its own; fusion then merges the lists, so a chunk
        that only one paraphrase surfaces is not lost behind the others. Reranking uses
        `anchor` - the question as asked - because scoring evidence against a paraphrase
        scores it against the wrong thing. The rerank pool is capped, so three queries
        cost three embeddings and one rerank, not three reranks.

        `exclude` drops already-shown chunks after reranking: the model asked again
        because the answer was not in what it saw, so the next slice is the useful one.
        """
        cleaned = [query.strip() for query in queries if query.strip()]
        if not cleaned:
            return []
        opts = self.spec.options
        wanted = k or opts.retrieve.k
        pool = max(wanted, opts.rerank.top_n)
        vectors = await self._embed_queries(cleaned)
        lists: list[list[Hit]] = []
        for query, vec in zip(cleaned, vectors, strict=True):
            lists.append(await self._search_vec(query, vec, pool, flt))
        fused = (
            lists[0]
            if len(lists) == 1
            else reciprocal_rank_fusion(lists, k=opts.retrieve.rrf_k)[:pool]
        )
        reranked = await self._rerank(anchor or cleaned[0], fused)
        if exclude:
            shown = set(exclude)
            reranked = [hit for hit in reranked if hit.chunk.id not in shown]
        return reranked[:wanted]

    async def _embed_queries(self, queries: Sequence[str]) -> list[Embedding]:
        embedder = self._need("embedder")
        opts = self.spec.options
        vectors = await self._stage(
            "embedder", "embed", lambda: embedder.embed(list(queries), opts.embed, kind="query")
        )
        if len(vectors) != len(queries):
            raise EmbedFailed(
                f"embedder returned {len(vectors)} vectors for {len(queries)} queries"
            )
        return list(vectors)

    async def _search_vec(
        self, query: str, vec: Embedding, wanted: int, flt: StoreFilter | None
    ) -> list[Hit]:
        """One query against one embedding: dense, or dense + lexical through RRF."""
        opts = self.spec.options
        retriever = self._parts.get("retriever")
        if retriever is not None:
            if not isinstance(retriever, Retriever):
                raise ConfigError("retriever stage does not implement Retriever")
            request = RetrievalRequest(
                query=query,
                embedding=vec,
                k=wanted,
                ns=self.namespace,
                mode=opts.retrieve.mode,
                filter=flt,
            )
            return list(
                await self._stage("retriever", "retrieve", lambda: retriever.retrieve(request))
            )
        if opts.retrieve.mode == "hybrid":
            store = self._need("store")
            if not isinstance(store, LexicalIndex):
                raise CapabilityMismatch(
                    f"store:{store.name}: retrieve.mode=hybrid needs a LexicalIndex implementation"
                )
            dense = await self._stage(
                "store", "query", lambda: store.query(self.namespace, vec, wanted, flt)
            )
            lexical = await self._stage(
                "store",
                "search_lexical",
                lambda: store.search_lexical(self.namespace, query, wanted, flt),
            )
            return reciprocal_rank_fusion([dense, lexical], k=opts.retrieve.rrf_k)[:wanted]
        store = self._need("store")
        return list(
            await self._stage(
                "store", "query", lambda: store.query(self.namespace, vec, wanted, flt)
            )
        )

    async def _rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        reranker = self._parts.get("reranker")
        if reranker is None:
            return hits
        if not isinstance(reranker, Reranker):
            raise ConfigError("reranker stage does not implement Reranker")
        return list(
            await self._stage(
                "reranker", "rerank", lambda: reranker.rerank(query, hits, self.spec.options.rerank)
            )
        )

    async def ask(
        self,
        query: str,
        flt: StoreFilter | None = None,
        *,
        k: int | None = None,
        candidates: int | None = None,
        max_per_document: int | None = None,
        history: Sequence[Turn] = (),
        hits: Sequence[Hit] | None = None,
        escalate: bool = False,
        progress: ProgressSink | None = None,
    ) -> Answer:
        """One question. `history` is earlier dialogue, passed through to the answerer.

        `k` is the retrieval window the answerer sees; the spec's `retrieve.k` is the
        default. `candidates` widens the pre-rerank pool, the same split `/search` exposes:
        a chunk dense retrieval ranks below `k` can still reach the reranker. Both are
        per-request because they change cost, not stored bytes.

        `hits` reuses a retrieval the caller already did, so a harness that scores
        retrieval ids does not pay for the same search twice; when it is given, `k` and
        `candidates` describe nothing and are ignored. The caller owns the namespace: hits
        from another pipeline would answer from another index.

        `escalate=True` allows the second answerer to run, and only when the spec declares
        one and the first answer said `refused=True`. Escalation is off by default: it is
        an on-demand deep search, not a silent second bill on every question.

        `progress` observes the turn while it runs. The pipeline always installs its own
        collector, so `Answer.steps` is filled even when no app is watching; a listener
        receives the same events, ending with `AnswerCompleted`.
        """
        with self._tracer.span("pipeline.ask", {"namespace": self.namespace}):
            opts = self.spec.options
            steps: dict[int, AgentStep] = {}

            def collect(event: ProgressEvent) -> None:
                # Events are the source of truth: a plugin announces a step, then fills
                # in its hit count and duration. The turn ends with the collected list on
                # the answer, so the field is never a dead copy. A text delta is not a
                # step: it is forwarded untouched and never enters `Answer.steps`.
                if isinstance(event, StepStarted):
                    steps[event.step] = AgentStep(
                        step=event.step, kind=event.kind, query=event.query
                    )
                elif isinstance(event, HitsFound):
                    steps[event.step] = AgentStep(
                        step=event.step,
                        kind=event.kind,
                        query=event.query,
                        hits=len(event.hits),
                        duration_ms=event.duration_ms,
                    )
                if progress is not None:
                    progress(event)

            # History comes from the request only; anything in the spec is ignored.
            answer_opts = opts.answer.model_copy(
                update={"history": tuple(history), "progress": collect}
            )
            wanted = k if k is not None else opts.retrieve.k
            if hits is not None:
                found = list(hits)
            else:
                pool = wanted if candidates is None else max(wanted, candidates)
                found = (await self.retrieve(query, k=pool, flt=flt))[:wanted]
            found = pack(
                found,
                max_per_document=(
                    opts.answer.context.max_per_document
                    if max_per_document is None
                    else max_per_document
                ),
                reorder=opts.answer.context.reorder,
            )

            answerer = self._need("answerer")
            with self._tracer.span("stage.answerer.answer", {"plugin": answerer.name}):
                try:
                    with anyio.fail_after(opts.budget.deadline_s):
                        answer = await answerer.answer(query, found, answer_opts)
                except TimeoutError as exc:
                    raise DeadlineExceeded(
                        f"answerer:{answerer.name} exceeded {opts.budget.deadline_s}s"
                    ) from exc
            answer = self._finalize(answer, found)
            if escalate and answer.refused is True:
                answer = await self._escalate(
                    query, answer, found, answer_opts, collect, steps=steps
                )
            collected = tuple(steps[key] for key in sorted(steps))
            if collected:
                answer = answer.model_copy(update={"steps": collected})
            if progress is not None:
                progress(AnswerCompleted(answer=answer))
            return answer

    async def _escalate(
        self,
        query: str,
        first: Answer,
        found: list[Hit],
        answer_opts: AnswerOptions,
        collect: Callable[[ProgressEvent], None],
        *,
        steps: dict[int, AgentStep],
    ) -> Answer:
        """Run the deeper answerer with what the first one already saw.

        The first answer stays the fallback: a deeper answerer that fails, times out or
        exceeds its slice of the budget must not turn an honest refusal into an error. Its
        refusal, when it refuses too, is returned instead of the first one - it knows what
        it searched and that is the useful text.
        """
        target = self.spec.escalation_target()
        if target is None:
            return first
        deeper = self._escalations.get(target.id)
        if deeper is None:
            return first

        prior = PriorAttempt(
            refusal_text=first.text,
            chunk_ids=tuple(hit.chunk.id for hit in found),
        )
        # The refusal enters history as an assistant turn: the deeper plugin builds its
        # own messages, and a system-side kick in the middle would ignore the dialogue.
        history = (
            *answer_opts.history,
            Turn(role="assistant", text=first.text, citations=first.citations),
        )
        offset = max(steps, default=0)

        def shifted(event: ProgressEvent) -> None:
            # Both phases share one step list, so the second phase restarts after the
            # first one's last step instead of overwriting it.
            moved = (
                event.model_copy(update={"step": event.step + offset})
                if isinstance(event, (StepStarted, HitsFound))
                else event
            )
            collect(moved)

        collect(StepStarted(step=offset + 1, kind="escalate", query=query))
        deep_opts = answer_opts.model_copy(
            update={"prior": prior, "history": history, "progress": shifted}
        )
        budget = min(self.spec.options.budget.escalation_s, self.spec.options.budget.deadline_s)
        started = time.monotonic()
        name = target.id or target.plugin
        try:
            with anyio.fail_after(budget):
                deep = await deeper.answer(query, found, deep_opts)
        except (OcrRagError, TimeoutError) as exc:
            # A timeout carries no message of its own, and "failed:" with nothing after it
            # is not a diagnostic: name the slice and the class instead.
            reason = str(exc).strip() or (
                f"{type(exc).__name__} after {budget:g}s"
                if isinstance(exc, TimeoutError)
                else type(exc).__name__
            )
            log.warning("escalation to answerer:%s failed: %s", name, reason)
            failed = EscalationInfo(
                answerer=name,
                outcome="failed",
                first_refusal=first.text[:400],
                prior_chunks=len(prior.chunk_ids),
                seconds=round(time.monotonic() - started, 1),
                error=reason[:200],
            )
            return first.model_copy(update={"escalation": failed})
        deep = self._finalize(deep, found)
        info = EscalationInfo(
            answerer=name,
            outcome="refused" if deep.refused else "answered",
            first_refusal=first.text[:400],
            prior_chunks=len(prior.chunk_ids),
            seconds=round(time.monotonic() - started, 1),
        )
        return deep.model_copy(update={"escalation": info})

    # --- lifecycle ---------------------------------------------------------

    async def aclose(self) -> None:
        await _aclose_all(self._parts)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    # --- helpers -----------------------------------------------------------

    def part(self, port: str) -> Plugin | None:
        """Escape hatch for tests and diagnostics. Production code must use use cases."""
        return self._parts.get(port)

    @overload
    def _need(self, port: Literal["connector"]) -> Connector: ...
    @overload
    def _need(self, port: Literal["ocr"]) -> OcrEngine: ...
    @overload
    def _need(self, port: Literal["chunker"]) -> Chunker: ...
    @overload
    def _need(self, port: Literal["contextualizer"]) -> Contextualizer: ...
    @overload
    def _need(self, port: Literal["embedder"]) -> Embedder: ...
    @overload
    def _need(self, port: Literal["store"]) -> Store: ...
    @overload
    def _need(self, port: Literal["retriever"]) -> Retriever: ...
    @overload
    def _need(self, port: Literal["reranker"]) -> Reranker: ...
    @overload
    def _need(self, port: Literal["answerer"]) -> Answerer: ...
    @overload
    def _need(self, port: str) -> Plugin: ...
    def _need(self, port: str) -> Plugin:
        plugin = self._parts.get(port)
        if plugin is None:
            raise ConfigError(f"pipeline has no '{port}' stage, required for this operation")
        return plugin

    async def _stage(self, port: str, op: str, fn: Callable[[], Awaitable[T]]) -> T:
        """Deadline + transient retries + span for one port call."""
        plugin = self._need(port)
        opts = self.spec.options
        with self._tracer.span(f"stage.{port}.{op}", {"plugin": plugin.name}):
            attempt = 0
            while True:
                attempt += 1
                try:
                    with anyio.fail_after(opts.budget.stage_deadline_s):
                        return await fn()
                except TimeoutError as exc:
                    raise DeadlineExceeded(
                        f"{port}:{plugin.name}.{op} exceeded {opts.budget.stage_deadline_s}s"
                    ) from exc
                except TransientError:
                    if attempt > opts.retry.transient:
                        raise
                    delay = min(opts.retry.max_backoff_s, opts.retry.backoff_s * 2 ** (attempt - 1))
                    await anyio.sleep(delay)

    def _finalize(self, answer: Answer, hits: list[Hit]) -> Answer:
        if answer.citations:
            return answer
        if not self.spec.options.answer.auto_citations:
            return answer
        citations = tuple(
            Citation(
                document_id=hit.chunk.document_id,
                chunk_id=hit.chunk.id,
                page_from=hit.chunk.page_from,
                page_to=hit.chunk.page_to,
                # Auto-citations have no marker, so the answer's own words pick the
                # window; the head of a chunk is where the previous one stopped, not
                # where this answer's evidence is.
                snippet=citation_snippet(hit.chunk.text, claim=answer.text),
                source=hit.source,
                block_ids=hit.chunk.block_ids,
            )
            for hit in hits[: self.spec.options.answer.max_citations]
        )
        return answer.model_copy(update={"citations": citations, "grounding": "auto"})


def make_multi_search(pipeline: Pipeline) -> MultiSearchFn:
    """Facade for a plugin whose tool takes several reformulations in one call."""

    async def search_many(
        queries: Sequence[str],
        k: int | None = None,
        flt: StoreFilter | None = None,
        *,
        anchor: str | None = None,
        exclude: Collection[str] = (),
    ) -> list[Hit]:
        return await pipeline.retrieve_many(queries, k=k, flt=flt, anchor=anchor, exclude=exclude)

    return search_many


def make_search(pipeline: Pipeline) -> SearchFn:
    """Retrieval facade for plugins that search from inside a loop (agentic answerers)."""

    async def search(
        query: str,
        k: int | None = None,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        return await pipeline.retrieve(query, k=k, flt=flt)

    return search


# Options that change the stored bytes. Retrieval, reranking, answer and budgets are
# per-request knobs: turning a reranker on must not demand a reindex.
INDEX_OPTION_FIELDS: tuple[str, ...] = ("ocr", "chunk", "embed")


def hash_spec(spec: PipelineSpec) -> str:
    """Full runtime fingerprint: every stage, every option, minus per-turn dialogue."""
    payload: dict[str, Any] = spec.model_dump(mode="json")
    # Per-request dialogue is not part of pipeline identity: hashing it would change the
    # namespace on every chat turn and force a full reindex. Drop the key instead of
    # emptying it, so hashes computed before `history` existed stay valid.
    payload["options"]["answer"].pop("history", None)
    # `AnswerOptions.progress` is excluded at the field level: a callback has no JSON form.
    # A trace sink is diagnostics, not pipeline identity: a run with `trace_path` set must
    # share the namespace of an untraced one, or turning tracing on would re-index the
    # corpus and make the two runs incomparable.
    for stage in payload.get("stages", ()):
        stage.get("config", {}).pop("trace_path", None)
    return _digest(payload)


def index_hash(spec: PipelineSpec) -> str:
    """Index fingerprint: the corpus, the stages that shape it, and their options.

    A namespace is derived from this, so two pipelines that store the same bytes share
    an index, and two that do not, never do. Answerer, retriever, reranker and their
    options are deliberately absent.
    """
    options = spec.options.model_dump(mode="json")
    payload: dict[str, Any] = {
        "corpus": spec.corpus,
        "corpus_version": spec.corpus_version,
        # Only the fields that decide the stored bytes. `id`, `escalate_to` and the rest of
        # `StageRef` describe how a stage participates in a query, so hashing them would
        # send every user of an existing index to reindex over a spelling change.
        "stages": [
            {"port": stage.port, "plugin": stage.plugin, "config": stage.config}
            for stage in spec.enabled_stages()
            if stage.port in INDEX_PORTS
        ],
        "options": {field: options[field] for field in INDEX_OPTION_FIELDS},
    }
    return _digest(payload)


def _stage_key(spec: PipelineSpec, stage: StageRef) -> str:
    """Parts are keyed by port; a second answerer needs a key of its own."""
    if not STAGE_KINDS[stage.port].chained:
        return stage.port
    primary = spec.primary_answerer()
    if stage is primary:
        return stage.port
    return f"{stage.port}:{stage.id or stage.plugin}"


def _digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _in_page_units(reading: Page, page: Page) -> tuple[Block, ...]:
    """Move a reading's boxes from the raster's frame into the page's own units.

    The engine answers in the frame of the image it was given: a page rendered at 200 dpi
    comes back with boxes in pixels, while the store keeps this page in its own units
    (`Page.width` x `Page.height`). Copying the boxes across unscaled is invisible until the
    chunker, which orders blocks by geometry, reads the page in a different order.

    The reading's own size is the frame — never a constant the caller assumed, because a
    large page is downscaled before it is sent. A reading that does not report one is taken
    at face value, which is what the conformance suite requires of every engine.
    """
    if reading.width <= 0 or reading.height <= 0 or page.width <= 0 or page.height <= 0:
        return reading.blocks
    sx = page.width / reading.width
    sy = page.height / reading.height
    if sx == 1.0 and sy == 1.0:
        return reading.blocks
    return tuple(
        block
        if block.bbox is None
        else block.model_copy(
            update={
                "bbox": BBox(
                    x0=block.bbox.x0 * sx,
                    y0=block.bbox.y0 * sy,
                    x1=block.bbox.x1 * sx,
                    y1=block.bbox.y1 * sy,
                )
            }
        )
        for block in reading.blocks
    )


def derive_namespace(spec: PipelineSpec, parts: Mapping[str, Plugin], index_digest: str) -> str:
    """Namespace = corpus + embedding space + index fingerprint. Derived, never configured."""
    embedder = parts.get("embedder")
    if not isinstance(embedder, Embedder):
        return f"{spec.corpus}_{spec.corpus_version}_{index_digest[:8]}"
    return f"{spec.corpus}_{spec.corpus_version}_{embedder.name}_{embedder.dim}_{index_digest[:8]}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_name(uri: str) -> str:
    """Human-facing name of a source: the decoded basename, never a path.

    Connectors name sources with uris (`subset30/act.pdf`, `scan%20final.pdf`); a list
    that shows a uri shows an address. Percent-decoding happens once, here, so no client
    has to guess whether the name is encoded.
    """
    name = unquote(uri.replace("\\", "/").rsplit("/", 1)[-1])
    return name or uri


# `ingest_document` takes a `source_name` argument; this alias keeps the helper reachable
# inside that method, where the parameter shadows the module name.
_name_from_uri = source_name


async def _collect(refs: AsyncIterator[SourceRef]) -> tuple[SourceRef, ...]:
    """Drain a connector's discovery stream, so it fits the budgeted `_stage` contract."""
    return tuple([ref async for ref in refs])


def _require_same_chunks(before: Sequence[Chunk], after: Sequence[Chunk]) -> None:
    """A contextualizer may only prepend text: identity, order and provenance belong elsewhere.

    The same rules are checked by `check_contextualizer`, but conformance runs in tests, not
    in production, and a plugin that silently drops a chunk would leave the index smaller than
    the document. So the pipeline guards the contract on every ingest, before any embedding.
    """
    if len(before) != len(after):
        raise ContextFailed(f"contextualizer returned {len(after)} chunks for {len(before)}")
    for old, new in zip(before, after, strict=True):
        if (old.id, old.order) != (new.id, new.order):
            raise ContextFailed(
                f"contextualizer changed chunk identity: "
                f"{old.id}#{old.order} -> {new.id}#{new.order}"
            )
        if old.document_id != new.document_id:
            raise ContextFailed(f"contextualizer changed document_id in {old.id}")
        if (old.page_from, old.page_to) != (new.page_from, new.page_to):
            raise ContextFailed(f"contextualizer changed the page span in {old.id}")
        if not new.text.endswith(old.text):
            raise ContextFailed(
                f"contextualizer must only prepend to text, it rewrote the chunk: {old.id}"
            )
        if len(new.text) <= len(old.text):
            raise ContextFailed(f"contextualizer returned the chunk unchanged: {old.id}")


async def _aclose_all(parts: Mapping[str, Plugin]) -> None:
    errors: list[Exception] = []
    for port in reversed(tuple(parts)):
        plugin = parts[port]
        try:
            await plugin.aclose()
        except Exception as exc:  # boundary: close best effort, keep first error
            errors.append(exc)
    if errors:
        raise errors[0]


__all__ = [
    "Pipeline",
    "derive_namespace",
    "hash_spec",
    "index_hash",
    "make_search",
]
