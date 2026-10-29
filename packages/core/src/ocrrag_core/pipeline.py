"""Pipeline orchestration: build stage plugins from a spec, run ingest and ask.

The core is deliberately dumb: it sequences calls, checks capabilities up front and
never branches on a concrete plugin name. Agentic RAG is not special-cased here: the
loop lives in an answerer plugin, which receives `deps["search"]` (a retrieval facade)
and a hard budget from `AnswerOptions`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self

import anyio

from .errors import CapabilityMismatch, ConfigError, DeadlineExceeded, EmbedFailed
from .fusion import reciprocal_rank_fusion
from .packing import pack
from .ports import PORTS, STAGE_ORDER, SearchFn
from .registry import Registry
from .spec import PipelineSpec, load_spec
from .types import (
    Answer,
    ChunkVec,
    Citation,
    Document,
    Hit,
    RawDoc,
    RetrievalRequest,
    SourceRef,
    StoreFilter,
)


class Pipeline:
    def __init__(self, spec: PipelineSpec, parts: Mapping[str, Any]) -> None:
        self.spec = spec
        self._parts = dict(parts)

    # --- construction ------------------------------------------------------

    @classmethod
    async def build(cls, spec: PipelineSpec, registry: Registry) -> Self:
        created: dict[str, Any] = {}
        refs: dict[str, Any] = {}
        for port in STAGE_ORDER:
            ref = spec.stage(port)
            if ref is None:
                continue
            created[port] = registry.create(port, ref.plugin)
            refs[port] = ref

        _validate_capabilities(spec, created)

        parts: dict[str, Any] = {}
        try:
            for port in STAGE_ORDER:
                if port not in created:
                    continue
                plugin = created[port]
                deps: dict[str, Any] = dict(parts)
                if port == "answerer":
                    deps["search"] = make_search(spec, parts)
                settings = plugin.settings_model.model_validate(refs[port].config)
                await plugin.setup(settings, MappingProxyType(deps))
                parts[port] = plugin
        except Exception:
            await _aclose_all(parts)
            raise
        return cls(spec, parts)

    @classmethod
    async def from_yaml(cls, path: str | Path, registry: Registry) -> Self:
        return await cls.build(load_spec(path), registry)

    # --- use cases ---------------------------------------------------------

    async def ingest(self, source: SourceRef | RawDoc) -> Document:
        """Fetch (if needed), OCR, chunk, embed, index. Idempotent per document id."""
        if isinstance(source, RawDoc):
            raw = source
        else:
            raw = await self._need("connector").fetch(source)

        if not raw.content_hash:
            raw = raw.model_copy(update={"content_hash": _sha256(raw.data)})

        doc = await self._need("ocr").to_document(raw)
        if not doc.id:
            doc = doc.model_copy(update={"id": raw.content_hash[:16]})

        opts = self.spec.options
        chunks = await self._need("chunker").chunk(doc, opts.chunk)
        vectors = await self._need("embedder").embed([c.text for c in chunks], opts.embed)
        if len(vectors) != len(chunks):
            raise EmbedFailed(f"embedder returned {len(vectors)} vectors for {len(chunks)} chunks")

        store = self._need("store")
        ns = self.spec.namespace
        await store.delete_document(ns, doc.id)
        if chunks:
            items = [
                ChunkVec(chunk=chunk, embedding=vec)
                for chunk, vec in zip(chunks, vectors, strict=True)
            ]
            await store.upsert(ns, items)
        return doc

    async def ask(self, query: str, flt: StoreFilter | None = None) -> Answer:
        """One-shot question. Works for plain and agentic answerers alike."""
        opts = self.spec.options
        hits = await _retrieve(self.spec, self._parts, query, opts.retrieve.k, flt)
        hits = pack(
            hits,
            max_per_document=opts.answer.context.max_per_document,
            reorder=opts.answer.context.reorder,
        )

        answerer = self._need("answerer")
        try:
            with anyio.fail_after(opts.answer.budget.deadline_s):
                answer = await answerer.answer(query, hits, opts.answer)
        except TimeoutError as exc:
            raise DeadlineExceeded(
                f"answerer:{answerer.name} exceeded {opts.answer.budget.deadline_s}s"
            ) from exc
        return _attach_citations(answer, hits, opts.answer.max_citations)

    # --- lifecycle ---------------------------------------------------------

    async def aclose(self) -> None:
        await _aclose_all(self._parts)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    # --- helpers -----------------------------------------------------------

    def part(self, port: str) -> Any:
        return self._parts.get(port)

    def _need(self, port: str) -> Any:
        return _need(self._parts, port)


def _need(parts: Mapping[str, Any], port: str) -> Any:
    plugin = parts.get(port)
    if plugin is None:
        raise ConfigError(f"pipeline has no '{port}' stage, required for this operation")
    return plugin


async def _retrieve(
    spec: PipelineSpec,
    parts: Mapping[str, Any],
    query: str,
    k: int,
    flt: StoreFilter | None,
) -> list[Hit]:
    """Embed -> dense or hybrid search -> optional rerank. Shared by ask() and the facade."""
    opts = spec.options
    embedder = _need(parts, "embedder")
    vectors = await embedder.embed([query], opts.embed)
    vec = vectors[0]
    ns = spec.namespace

    retriever = parts.get("retriever")
    if retriever is not None:
        request = RetrievalRequest(
            query=query, embedding=vec, k=k, ns=ns, mode=opts.retrieve.mode, filter=flt
        )
        hits: list[Hit] = list(await retriever.retrieve(request))
    elif opts.retrieve.mode == "hybrid":
        store = _need(parts, "store")
        dense = await store.query(ns, vec, k, flt)
        lexical = await store.search_lexical(ns, query, k, flt)
        hits = reciprocal_rank_fusion([dense, lexical], k=opts.retrieve.rrf_k)[:k]
    else:
        hits = list(await _need(parts, "store").query(ns, vec, k, flt))

    reranker = parts.get("reranker")
    if reranker is not None:
        hits = list(await reranker.rerank(query, hits, opts.rerank))
    return hits


def make_search(spec: PipelineSpec, parts: Mapping[str, Any]) -> SearchFn:
    """Retrieval facade for plugins that need to search from inside a loop."""

    async def search(
        query: str,
        k: int | None = None,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        return await _retrieve(spec, parts, query, k or spec.options.retrieve.k, flt)

    return search


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _attach_citations(answer: Answer, hits: list[Hit], max_citations: int) -> Answer:
    if answer.citations:
        return answer
    citations = tuple(
        Citation(
            document_id=hit.chunk.document_id,
            chunk_id=hit.chunk.id,
            page_from=hit.chunk.page_from,
            page_to=hit.chunk.page_to,
            snippet=hit.chunk.text[:280],
            source=hit.source,
        )
        for hit in hits[:max_citations]
    )
    return answer.model_copy(update={"citations": citations})


async def _aclose_all(parts: Mapping[str, Any]) -> None:
    errors: list[Exception] = []
    for port in reversed(STAGE_ORDER):
        plugin = parts.get(port)
        if plugin is None:
            continue
        try:
            await plugin.aclose()
        except Exception as exc:
            errors.append(exc)
    if errors:
        raise errors[0]


def _validate_capabilities(spec: PipelineSpec, parts: Mapping[str, Any]) -> None:
    ocr = parts.get("ocr")
    embedder = parts.get("embedder")
    store = parts.get("store")
    answerer = parts.get("answerer")
    opts = spec.options

    if ocr is not None:
        caps = ocr.capabilities
        if opts.ocr.bbox and not caps.bbox:
            raise CapabilityMismatch(f"ocr:{ocr.name}: bbox requested, not supported")
        if opts.ocr.tables and not caps.tables:
            raise CapabilityMismatch(f"ocr:{ocr.name}: tables requested, not supported")
        requested = [lang for lang in opts.ocr.languages if lang != "*"]
        if "*" not in caps.languages and any(lang not in caps.languages for lang in requested):
            raise CapabilityMismatch(
                f"ocr:{ocr.name}: languages {requested} not in {caps.languages}"
            )
        if parts.get("chunker") is not None and opts.chunk.respect_layout and not caps.layout:
            raise CapabilityMismatch(
                f"ocr:{ocr.name}: chunker.respect_layout=true but OCR has no layout"
            )

    if (
        store is not None
        and opts.retrieve.mode == "hybrid"
        and parts.get("retriever") is None
        and not isinstance(store, PORTS["lexical"])
    ):
        raise CapabilityMismatch(
            f"store:{store.name}: retrieve.mode=hybrid needs a lexical index (LexicalIndex port)"
        )

    if embedder is not None and store is not None and embedder.dim != store.dim:
        raise CapabilityMismatch(
            f"embedder:{embedder.name} dim={embedder.dim} != store:{store.name} dim={store.dim}"
        )

    if answerer is not None:
        window = _context_window(answerer.capabilities)
        if window is not None:
            estimate = opts.retrieve.k * opts.chunk.max_tokens
            if estimate > window:
                raise CapabilityMismatch(
                    f"answerer:{answerer.name}: k*max_tokens={estimate} exceeds context {window}"
                )


def _context_window(caps: Any) -> int | None:
    raw = caps.extra.get("context_window")
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None
