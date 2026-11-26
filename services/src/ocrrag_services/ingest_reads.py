"""Getting documents in, as an app calls it: files, uploads, connector entries, the corpus.

One question - «put these bytes in the index» - asked nine ways, each of which differs only
in where the bytes come from. They were nine passthroughs in the facade, and every one of
them restated the use case's keyword arguments.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from .principal import Principal
from .use_cases import documents as document_use_cases
from .use_cases import ingest as ingest_use_case
from .views import (
    DeleteReport,
    DocumentInfo,
    IngestProgress,
    IngestReport,
    ScanReport,
    SourcesView,
    StagedUpload,
)

if TYPE_CHECKING:
    from .service import PipelineService


async def ingest_paths(
    service: PipelineService, principal: Principal, paths: Sequence[Path]
) -> tuple[IngestReport, ...]:
    return await ingest_use_case.ingest_paths(service, principal, paths)


async def ingest_file(
    service: PipelineService,
    principal: Principal,
    path: Path,
    *,
    progress: IngestProgress | None = None,
) -> IngestReport:
    return await ingest_use_case.ingest_file(service, principal, path, progress=progress)


async def stage_upload(
    service: PipelineService, principal: Principal, *, name: str, data: bytes
) -> StagedUpload:
    return await ingest_use_case.stage_upload(service, principal, name=name, data=data)


async def ingest_upload(
    service: PipelineService,
    principal: Principal,
    upload_id: str,
    *,
    title: str = "",
    name: str = "",
    attrs: Mapping[str, str] | None = None,
    public: bool = False,
    progress: IngestProgress | None = None,
) -> IngestReport:
    return await ingest_use_case.ingest_upload(
        service,
        principal,
        upload_id,
        title=title,
        name=name,
        attrs=attrs,
        public=public,
        progress=progress,
    )


async def ingest_sources(
    service: PipelineService, principal: Principal, uris: Sequence[str]
) -> tuple[IngestReport, ...]:
    return await ingest_use_case.ingest_sources(service, principal, uris)


async def sources(service: PipelineService, principal: Principal) -> SourcesView:
    return await ingest_use_case.sources(service, principal)


async def ingest_source(
    service: PipelineService,
    principal: Principal,
    uri: str,
    *,
    title: str = "",
    progress: IngestProgress | None = None,
) -> IngestReport:
    return await ingest_use_case.ingest_source(
        service, principal, uri, title=title, progress=progress
    )


async def ingest_corpus(service: PipelineService, principal: Principal) -> tuple[IngestReport, ...]:
    return await ingest_use_case.ingest_corpus(service, principal)


async def delete_document(
    service: PipelineService, principal: Principal, document_id: str
) -> DeleteReport:
    return await document_use_cases.delete_document(service, principal, document_id)


async def update_document_meta(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    *,
    title: str | None = None,
    attrs: Mapping[str, str] | None = None,
) -> DocumentInfo:
    return await document_use_cases.update_document_meta(
        service, principal, document_id, title=title, attrs=attrs
    )


async def scan_sources(service: PipelineService, principal: Principal) -> ScanReport:
    return await document_use_cases.scan_sources(service, principal)


__all__ = [
    "delete_document",
    "ingest_corpus",
    "ingest_file",
    "ingest_paths",
    "ingest_source",
    "ingest_sources",
    "ingest_upload",
    "scan_sources",
    "sources",
    "stage_upload",
    "update_document_meta",
]
