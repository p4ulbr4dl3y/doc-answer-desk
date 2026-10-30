"""Use cases over one built pipeline: the only composition root above the core.

The service loads a spec, resolves plugins through the registry (entry points, never
imports), owns the pipeline lifecycle and returns data. Argparse, stdout, HTTP and
sessions belong to the apps layer.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Self

import anyio
import yaml
from ocrrag_core import (
    Answer,
    ConfigError,
    Hit,
    IngestResult,
    Pipeline,
    Registry,
    SourceRef,
    StoreFilter,
    Turn,
    load_spec,
)
from pydantic import ValidationError

from .documents import expand_paths, read_raw
from .models import ServiceModel
from .principal import Principal


class StageInfo(ServiceModel):
    port: str
    plugin: str


class SourceInfo(ServiceModel):
    """One discovered corpus entry: the connector's uri, nothing engine-specific."""

    uri: str


class PipelineInfo(ServiceModel):
    corpus: str
    corpus_version: str
    namespace: str
    index_hash: str
    pipeline_hash: str
    stages: tuple[StageInfo, ...]


class IngestReport(ServiceModel):
    document_id: str
    source: str
    pages: int
    chunks: int
    namespace: str

    @classmethod
    def from_result(cls, result: IngestResult) -> Self:
        return cls(
            document_id=result.document.id,
            source=result.document.source,
            pages=len(result.document.pages),
            chunks=len(result.chunks),
            namespace=result.namespace,
        )


class PipelineService:
    """One spec, one pipeline, one lifecycle. Close it or use it as a context manager."""

    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    @classmethod
    async def open(cls, spec_path: str | Path, *, registry: Registry | None = None) -> Self:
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
        return cls(pipeline)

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
        files = await anyio.to_thread.run_sync(expand_paths, tuple(paths))
        reports: list[IngestReport] = []
        for path in files:
            result = await self._pipeline.ingest_document(await read_raw(path))
            reports.append(IngestReport.from_result(result))
        return tuple(reports)

    async def sources(self, principal: Principal) -> tuple[SourceInfo, ...]:
        """What the connector discovers, in a stable order; the connector owns the where."""
        principal.require("ingest")
        refs = await self._pipeline.sources()
        return tuple(SourceInfo(uri=ref.uri) for ref in refs)

    async def ingest_source(self, principal: Principal, uri: str) -> IngestReport:
        """Ingest one discovered source; idempotent per document id."""
        principal.require("ingest")
        result = await self._pipeline.ingest_document(SourceRef(uri=uri))
        return IngestReport.from_result(result)

    async def ingest_corpus(self, principal: Principal) -> tuple[IngestReport, ...]:
        """Ingest everything the connector discovers.

        An empty corpus is a configuration mistake, not a no-op: the operator asked for an
        index and the pipeline has nothing to index.
        """
        principal.require("ingest")
        sources = await self.sources(principal)
        if not sources:
            raise ConfigError("connector found no sources")
        return tuple([await self.ingest_source(principal, source.uri) for source in sources])

    async def search(
        self,
        principal: Principal,
        query: str,
        *,
        k: int | None = None,
        flt: StoreFilter | None = None,
    ) -> tuple[Hit, ...]:
        """Ranked chunks without an answerer: the same retrieval `ask` performs.

        `k` widens or narrows the window for one call; `None` keeps the spec default.
        With a reranker, `k` is also the candidate pool the reranker sees: a chunk that
        dense retrieval ranks below `k` never reaches it. Agent answerers ask for a wider
        pool and truncate afterwards, so their defaults differ from a raw `k`.
        Scores are only comparable inside one result set, which `score_kind` makes explicit.
        """
        principal.require("ask")
        if not query.strip():
            raise ConfigError("query is empty")
        return tuple(await self._pipeline.retrieve(query, k=k, flt=flt))

    async def ask(
        self,
        principal: Principal,
        query: str,
        *,
        flt: StoreFilter | None = None,
        history: Sequence[Turn] = (),
    ) -> Answer:
        principal.require("ask")
        if not query.strip():
            raise ConfigError("query is empty")
        return await self._pipeline.ask(query, flt, history=history)

    async def aclose(self) -> None:
        await self._pipeline.aclose()


def _expand(path: Path) -> Path:
    return path.expanduser()


def _load_registry() -> Registry:
    registry = Registry()
    registry.load()
    return registry


__all__ = [
    "IngestReport",
    "PipelineInfo",
    "PipelineService",
    "ServiceModel",
    "SourceInfo",
    "StageInfo",
]
