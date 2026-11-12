"""Use cases over one built pipeline: the only composition root above the core.

The service loads a spec, resolves plugins through the registry (entry points, never
imports), owns the lifecycle and returns data; apps own argparse, stdout, HTTP and
sessions. The use cases live in `use_cases/`; this module keeps names, policy and lifecycle.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Self

import anyio
import yaml
from ocrrag_core import (
    Answer,
    BBox,
    ConfigError,
    OcrEffort,
    Pipeline,
    ProgressSink,
    Registry,
    StoreFilter,
    Turn,
    load_spec,
)
from ocrrag_lib_layout import FileLayoutStore, LayoutStore
from ocrrag_lib_storage import (
    DEFAULT_PAGE_CACHE_ROOT,
    DEFAULT_UPLOADS_ROOT,
    BlobStorage,
    PageCache,
    PageCacheStore,
)
from pydantic import ValidationError

from .blobs import default_blobs
from .keys import DEFAULT_KEY_TTL_DAYS, max_key_ttl_days
from .models import PageImage, ServiceModel, SourceBytes
from .policy import (
    DEFAULT_PAGE_MAX_SIDE,
    DEFAULT_PAGE_SIZE,
    DEFAULT_SEARCH_K,
    MAX_CORPUS_QUERY_CHARS,
    MAX_DOCUMENT_ATTR_CHARS,
    MAX_DOCUMENT_ATTRS,
    MAX_DOCUMENT_ORIGINS,
    MAX_DOCUMENT_TITLE_CHARS,
    MAX_FILTER_DOCUMENTS,
    MAX_INGEST_ITEMS,
    MAX_PAGE_MAX_SIDE,
    MAX_PAGE_SIZE,
    MAX_QUERY_CHARS,
    MAX_READ_CHUNKS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    ORIGIN_TOKENS,
    PROVENANCE_ATTRS,
    CorpusSort,
)
from .principal import Principal
from .use_cases import ask as ask_use_case
from .use_cases import documents as document_use_cases
from .use_cases import ingest as ingest_use_case
from .use_cases import pages as page_use_cases
from .use_cases import retrieval as retrieval_use_case
from .views import (
    AttrFacet,
    BlockView,
    CellView,
    DeleteReport,
    DocumentChunk,
    DocumentChunks,
    DocumentFacets,
    DocumentInfo,
    DocumentNotFound,
    DocumentPage,
    DocumentPages,
    DocumentReview,
    IngestProgress,
    IngestReport,
    KeyTtlDays,
    OriginFacet,
    PageLayout,
    PageReviewView,
    PageView,
    PipelineInfo,
    RegionReport,
    ReindexReport,
    RereadPageReport,
    RowView,
    ScanReport,
    ScanState,
    SearchHit,
    SourceChange,
    SourceGone,
    SourceInfo,
    SourcesView,
    StagedUpload,
    StageInfo,
    TableView,
    _box,
    _box_tuple,
)


class PipelineService:
    """One spec, one pipeline, one lifecycle. Close it or use it as a context manager."""

    def __init__(
        self,
        pipeline: Pipeline,
        *,
        blobs: BlobStorage | None = None,
        pages: PageCacheStore | None = None,
        layouts: LayoutStore | None = None,
    ) -> None:
        self._pipeline = pipeline
        self._blobs: BlobStorage = blobs or default_blobs(DEFAULT_UPLOADS_ROOT)
        self._pages: PageCacheStore = (
            pages if pages is not None else PageCache(DEFAULT_PAGE_CACHE_ROOT)
        )
        self._layouts: LayoutStore = layouts if layouts is not None else FileLayoutStore()

    @classmethod
    async def open(
        cls,
        spec_path: str | Path,
        *,
        registry: Registry | None = None,
        uploads_root: str | Path = DEFAULT_UPLOADS_ROOT,
        page_cache_root: str | Path = DEFAULT_PAGE_CACHE_ROOT,
        layouts_path: str | Path | None = None,
        blobs: BlobStorage | None = None,
        pages: PageCacheStore | None = None,
        layouts: LayoutStore | None = None,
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
        return cls(
            pipeline,
            blobs=blobs if blobs is not None else default_blobs(uploads_root),
            pages=pages if pages is not None else PageCache(page_cache_root),
            layouts=(
                layouts
                if layouts is not None
                else FileLayoutStore(Path(layouts_path) if layouts_path is not None else None)
            ),
        )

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
        described = self._pipeline.description()
        return PipelineInfo(
            corpus=described.corpus,
            corpus_version=described.corpus_version,
            namespace=described.namespace,
            index_hash=described.index_hash,
            pipeline_hash=described.pipeline_hash,
            stages=tuple(
                StageInfo(port=stage.port, plugin=stage.plugin) for stage in described.stages
            ),
            escalation=described.escalation,
            ocr_thorough=described.ocr_thorough,
            key_ttl=KeyTtlDays(
                # The default is what an issued key gets; the max is what a form may offer.
                default=min(DEFAULT_KEY_TTL_DAYS, max_key_ttl_days()),
                max=max_key_ttl_days(),
            ),
        )

    async def ingest_paths(
        self, principal: Principal, paths: Sequence[Path]
    ) -> tuple[IngestReport, ...]:
        return await ingest_use_case.ingest_paths(self, principal, paths)

    async def ingest_file(
        self, principal: Principal, path: Path, *, progress: IngestProgress | None = None
    ) -> IngestReport:
        return await ingest_use_case.ingest_file(self, principal, path, progress=progress)

    async def stage_upload(self, principal: Principal, *, name: str, data: bytes) -> StagedUpload:
        return await ingest_use_case.stage_upload(self, principal, name=name, data=data)

    async def ingest_upload(
        self,
        principal: Principal,
        upload_id: str,
        *,
        title: str = "",
        name: str = "",
        progress: IngestProgress | None = None,
    ) -> IngestReport:
        return await ingest_use_case.ingest_upload(
            self, principal, upload_id, title=title, name=name, progress=progress
        )

    async def ingest_sources(
        self, principal: Principal, uris: Sequence[str]
    ) -> tuple[IngestReport, ...]:
        return await ingest_use_case.ingest_sources(self, principal, uris)

    async def sources(self, principal: Principal) -> SourcesView:
        return await ingest_use_case.sources(self, principal)

    async def ingest_source(
        self,
        principal: Principal,
        uri: str,
        *,
        title: str = "",
        progress: IngestProgress | None = None,
    ) -> IngestReport:
        return await ingest_use_case.ingest_source(
            self, principal, uri, title=title, progress=progress
        )

    async def ingest_corpus(self, principal: Principal) -> tuple[IngestReport, ...]:
        return await ingest_use_case.ingest_corpus(self, principal)

    async def delete_document(self, principal: Principal, document_id: str) -> DeleteReport:
        return await document_use_cases.delete_document(self, principal, document_id)

    async def update_document_meta(
        self,
        principal: Principal,
        document_id: str,
        *,
        title: str | None = None,
        attrs: Mapping[str, str] | None = None,
    ) -> DocumentInfo:
        return await document_use_cases.update_document_meta(
            self, principal, document_id, title=title, attrs=attrs
        )

    async def scan_sources(self, principal: Principal) -> ScanReport:
        return await document_use_cases.scan_sources(self, principal)

    async def document_page(
        self,
        principal: Principal,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        after: str | None = None,
        q: str | None = None,
        sort: CorpusSort = "id",
        origins: Sequence[str] = (),
        attrs: Sequence[tuple[str, str]] = (),
    ) -> DocumentPage:
        return await document_use_cases.document_page(
            self,
            principal,
            limit=limit,
            after=after,
            q=q,
            sort=sort,
            origins=origins,
            attrs=attrs,
        )

    async def document_label(self, principal: Principal, document_id: str) -> str:
        return await document_use_cases.document_label(self, principal, document_id)

    async def document_review(self, principal: Principal, document_id: str) -> DocumentReview:
        return await page_use_cases.document_review(self, principal, document_id)

    async def page_layout(self, principal: Principal, document_id: str, index: int) -> PageLayout:
        return await page_use_cases.page_layout(self, principal, document_id, index)

    async def put_page_layout(
        self,
        principal: Principal,
        document_id: str,
        index: int,
        page: PageView,
        *,
        expected_revision: int,
    ) -> PageLayout:
        return await page_use_cases.put_page_layout(
            self, principal, document_id, index, page, expected_revision=expected_revision
        )

    async def reindex_document(self, principal: Principal, document_id: str) -> ReindexReport:
        return await page_use_cases.reindex_document(self, principal, document_id)

    async def delete_page_layout(
        self,
        principal: Principal,
        document_id: str,
        index: int,
        *,
        expected_revision: int,
    ) -> PageLayout:
        return await page_use_cases.delete_page_layout(
            self, principal, document_id, index, expected_revision=expected_revision
        )

    async def recognize_region(
        self,
        principal: Principal,
        document_id: str,
        index: int,
        box: BBox,
    ) -> RegionReport:
        return await page_use_cases.recognize_region(self, principal, document_id, index, box)

    async def reread_page(
        self,
        principal: Principal,
        document_id: str,
        index: int,
        effort: OcrEffort = "auto",
    ) -> RereadPageReport:
        return await page_use_cases.reread_page(self, principal, document_id, index, effort)

    async def reread_document(
        self,
        principal: Principal,
        document_id: str,
        *,
        progress: IngestProgress | None = None,
        effort: OcrEffort = "auto",
    ) -> IngestReport:
        return await page_use_cases.reread_document(
            self, principal, document_id, progress=progress, effort=effort
        )

    async def page_image(
        self,
        principal: Principal,
        document_id: str,
        index: int,
        *,
        max_side: int = DEFAULT_PAGE_MAX_SIDE,
    ) -> PageImage:
        return await page_use_cases.page_image(
            self, principal, document_id, index, max_side=max_side
        )

    async def document_chunks(
        self,
        principal: Principal,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentChunks:
        return await retrieval_use_case.document_chunks(
            self, principal, document_id, page_from=page_from, page_to=page_to
        )

    async def document_pages(
        self,
        principal: Principal,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentPages:
        return await retrieval_use_case.document_pages(
            self, principal, document_id, page_from=page_from, page_to=page_to
        )

    async def document_raw(self, principal: Principal, document_id: str) -> SourceBytes:
        return await retrieval_use_case.document_raw(self, principal, document_id)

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
        return await ask_use_case.search(
            self,
            principal,
            query,
            k=k,
            candidates=candidates,
            max_per_document=max_per_document,
            flt=flt,
        )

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
        escalate: bool = False,
        progress: ProgressSink | None = None,
    ) -> Answer:
        return await ask_use_case.ask(
            self,
            principal,
            query,
            k=k,
            candidates=candidates,
            max_per_document=max_per_document,
            flt=flt,
            history=history,
            escalate=escalate,
            progress=progress,
        )

    async def aclose(self) -> None:
        await self._pipeline.aclose()


def _expand(path: Path) -> Path:
    return path.expanduser()


def _load_registry() -> Registry:
    registry = Registry()
    registry.load()
    return registry


__all__ = [
    "DEFAULT_PAGE_MAX_SIDE",
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_SEARCH_K",
    "MAX_CORPUS_QUERY_CHARS",
    "MAX_DOCUMENT_ATTRS",
    "MAX_DOCUMENT_ATTR_CHARS",
    "MAX_DOCUMENT_ORIGINS",
    "MAX_DOCUMENT_TITLE_CHARS",
    "MAX_FILTER_DOCUMENTS",
    "MAX_INGEST_ITEMS",
    "MAX_PAGE_MAX_SIDE",
    "MAX_PAGE_SIZE",
    "MAX_QUERY_CHARS",
    "MAX_READ_CHUNKS",
    "MAX_SEARCH_CANDIDATES",
    "MAX_SEARCH_K",
    "MIN_SEARCH_K",
    "ORIGIN_TOKENS",
    "PROVENANCE_ATTRS",
    "AttrFacet",
    "BlockView",
    "CellView",
    "CorpusSort",
    "DeleteReport",
    "DocumentChunk",
    "DocumentChunks",
    "DocumentFacets",
    "DocumentInfo",
    "DocumentNotFound",
    "DocumentPage",
    "DocumentPages",
    "DocumentReview",
    "IngestReport",
    "OriginFacet",
    "PageImage",
    "PageLayout",
    "PageReviewView",
    "PageView",
    "PipelineInfo",
    "PipelineService",
    "RegionReport",
    "ReindexReport",
    "RereadPageReport",
    "RowView",
    "ScanReport",
    "ScanState",
    "SearchHit",
    "ServiceModel",
    "SourceBytes",
    "SourceChange",
    "SourceGone",
    "SourceInfo",
    "SourcesView",
    "StageInfo",
    "StagedUpload",
    "TableView",
    "_box",
    "_box_tuple",
]
