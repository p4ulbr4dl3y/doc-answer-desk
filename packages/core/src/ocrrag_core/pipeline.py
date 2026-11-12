"""Pipeline orchestration: stages from a spec, strict capabilities, budgets, tracing.

Deliberately no branching on plugin names, no `if agentic:`. Agentic RAG is an answerer
plugin that loops over `deps["search"]`; the core only enforces budgets and provenance.

This module is the facade: construction, lifecycle and the shared stage runner stay here,
while each use case lives in a module named after its reason to change. Those modules take
the pipeline as their first argument, so `Pipeline` stays the only object a caller sees.
"""

# These modules are one implementation of `Pipeline`: private members are package-internal.
# pyright: reportPrivateUsage=false, reportUnusedFunction=false

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Literal, Self, TypeVar, cast, overload

import anyio
from pydantic import ValidationError

from .corrections import PageVersion
from .errors import ConfigError, DeadlineExceeded, TransientError
from .pipeline_answer import (
    _escalate,
    _finalize,
    _scoped_multi_search,
    _scoped_search,
    ask,
)
from .pipeline_catalog import (
    delete_document,
    document,
    document_by_hash,
    document_chunks,
    document_stat,
    document_stats,
    documents_by_source,
    fetch_raw,
    source_hash,
    source_name,
    sources,
    update_document_meta,
)
from .pipeline_identity import _stage_key, derive_namespace, hash_spec, index_hash
from .pipeline_ingest import (
    _index,
    ingest,
    ingest_document,
    recognize_page,
    reindex_document,
    reread_page,
)
from .pipeline_retrieval import _embed_queries, _rerank, _search_vec, retrieve, retrieve_many
from .ports import (
    Answerer,
    Chunker,
    Connector,
    Contextualizer,
    Embedder,
    MultiSearchFn,
    OcrEngine,
    Plugin,
    PluginDeps,
    Reranker,
    Retriever,
    SearchFn,
    Store,
)
from .registry import Registry
from .rules import check_rules
from .spec import PipelineSpec, load_spec
from .stage_kinds import STAGE_KINDS, validate_structure
from .tracing import NULL_TRACER, Tracer
from .types import (
    AgentStep,
    Answer,
    AnswerOptions,
    Chunk,
    ConnectorInfo,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    Hit,
    IngestEvent,
    IngestResult,
    OcrEffort,
    Page,
    PipelineDescription,
    ProgressEvent,
    ProgressSink,
    RawDoc,
    SourceKind,
    SourceRef,
    StageDescription,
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
                try:
                    settings = plugin.settings_model.model_validate(stage.config)
                except ValidationError as exc:
                    raise ConfigError(f"{stage.key}: invalid plugin config: {exc}") from exc
                await plugin.setup(settings, pipeline._plugin_deps(stage.port))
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

    def _plugin_deps(self, port: str) -> PluginDeps:
        """Only the capabilities the stage kind declares; a plugin gets no full bag."""
        injected = STAGE_KINDS[port].injects
        return PluginDeps(
            search=make_search(self) if "search" in injected else None,
            search_many=make_multi_search(self) if "search_many" in injected else None,
            store=(self._need("store") if "store" in injected and "store" in self._parts else None),
        )

    # --- use cases ---------------------------------------------------------

    def description(self) -> PipelineDescription:
        """What a caller may know about this pipeline, without reading its spec."""
        connector = self._parts.get("connector")
        # The second answerer is named only when the spec really chains to it: a client
        # hides the deeper search on an empty string, so the answer has to be the built
        # pipeline's, not the spec's intention.
        target = self.spec.escalation_target()
        ocr = self._parts.get("ocr")
        return PipelineDescription(
            corpus=self.spec.corpus,
            corpus_version=self.spec.corpus_version,
            namespace=self.namespace,
            index_hash=self.index_hash,
            pipeline_hash=self.pipeline_hash,
            stages=tuple(
                StageDescription(port=stage.port, plugin=stage.plugin)
                for stage in self.spec.enabled_stages()
            ),
            connector=cast(Connector, connector).describe()
            if connector is not None
            else ConnectorInfo(),
            escalation=target.plugin if target is not None else "",
            ocr_thorough=ocr is not None and cast(OcrEngine, ocr).capabilities.thorough,
        )

    async def sources(self) -> tuple[SourceRef, ...]:
        return await sources(self)

    async def ingest(self, source: SourceRef | RawDoc) -> Document:
        return await ingest(self, source)

    async def ingest_document(
        self,
        source: SourceRef | RawDoc,
        *,
        title: str = "",
        attrs: Mapping[str, str] | None = None,
        source_name: str = "",
        origin: SourceKind = "",
        progress: Callable[[IngestEvent], None] | None = None,
        versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
        keep_corrected: Document | None = None,
    ) -> IngestResult:
        return await ingest_document(
            self,
            source,
            title=title,
            attrs=attrs,
            source_name=source_name,
            origin=origin,
            progress=progress,
            versions_for=versions_for,
            keep_corrected=keep_corrected,
        )

    async def _index(
        self,
        doc: Document,
        report: Callable[[str], None],
        *,
        persist: Document | None = None,
    ) -> list[Chunk]:
        return await _index(self, doc, report, persist=persist)

    async def reindex_document(
        self,
        document_id: str,
        *,
        versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
        progress: Callable[[IngestEvent], None] | None = None,
    ) -> int:
        return await reindex_document(
            self, document_id, versions_for=versions_for, progress=progress
        )

    async def reread_page(
        self,
        document_id: str,
        index: int,
        image: bytes,
        *,
        uri: str = "",
        versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
        progress: Callable[[IngestEvent], None] | None = None,
        effort: OcrEffort = "auto",
    ) -> IngestResult:
        return await reread_page(
            self,
            document_id,
            index,
            image,
            uri=uri,
            versions_for=versions_for,
            progress=progress,
            effort=effort,
        )

    async def recognize_page(self, image: bytes, *, uri: str = "region.png") -> Page:
        return await recognize_page(self, image, uri=uri)

    async def document_stats(self) -> tuple[DocumentStat, ...]:
        return await document_stats(self)

    async def document_by_hash(self, content_hash: str) -> DocumentStat | None:
        return await document_by_hash(self, content_hash)

    async def document_stat(self, document_id: str) -> DocumentStat | None:
        return await document_stat(self, document_id)

    async def documents_by_source(self, source: str) -> tuple[DocumentStat, ...]:
        return await documents_by_source(self, source)

    async def update_document_meta(
        self,
        document_id: str,
        *,
        title: str | None = None,
        attrs: Mapping[str, str] | None = None,
    ) -> DocumentStat | None:
        return await update_document_meta(self, document_id, title=title, attrs=attrs)

    async def delete_document(self, document_id: str) -> int:
        return await delete_document(self, document_id)

    async def fetch_raw(self, source: SourceRef) -> RawDoc:
        return await fetch_raw(self, source)

    async def source_hash(self, source: SourceRef) -> str:
        return await source_hash(self, source)

    async def document_chunks(
        self,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentChunks:
        return await document_chunks(self, document_id, page_from=page_from, page_to=page_to)

    async def document(
        self,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> Document | None:
        return await document(self, document_id, page_from=page_from, page_to=page_to)

    async def retrieve(
        self,
        query: str,
        *,
        k: int | None = None,
        candidates: int | None = None,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        return await retrieve(self, query, k=k, candidates=candidates, flt=flt)

    async def retrieve_many(
        self,
        queries: Sequence[str],
        *,
        k: int | None = None,
        flt: StoreFilter | None = None,
        anchor: str | None = None,
        exclude: Collection[str] = (),
    ) -> list[Hit]:
        return await retrieve_many(self, queries, k=k, flt=flt, anchor=anchor, exclude=exclude)

    async def _embed_queries(self, queries: Sequence[str]) -> list[Embedding]:
        return await _embed_queries(self, queries)

    async def _search_vec(
        self, query: str, vec: Embedding, wanted: int, flt: StoreFilter | None
    ) -> list[Hit]:
        return await _search_vec(self, query, vec, wanted, flt)

    async def _rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        return await _rerank(self, query, hits)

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
        return await ask(
            self,
            query,
            flt,
            k=k,
            candidates=candidates,
            max_per_document=max_per_document,
            history=history,
            hits=hits,
            escalate=escalate,
            progress=progress,
        )

    async def _escalate(
        self,
        query: str,
        first: Answer,
        found: list[Hit],
        answer_opts: AnswerOptions,
        collect: Callable[[ProgressEvent], None],
        searched: Sequence[str] = (),
        *,
        steps: dict[int, AgentStep],
    ) -> Answer:
        return await _escalate(self, query, first, found, answer_opts, collect, searched, steps)

    def _finalize(self, answer: Answer, hits: list[Hit]) -> Answer:
        return _finalize(self, answer, hits)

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


def make_multi_search(pipeline: Pipeline) -> MultiSearchFn:
    """Facade for a plugin whose tool takes several reformulations in one call."""
    return _scoped_multi_search(pipeline)


def make_search(pipeline: Pipeline) -> SearchFn:
    """Retrieval facade for plugins that search from inside a loop (agentic answerers)."""
    return _scoped_search(pipeline)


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
    "source_name",
]
