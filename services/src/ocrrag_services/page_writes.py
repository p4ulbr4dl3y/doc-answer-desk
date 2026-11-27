"""Writing to a page: its layout, a region read, a re-read of one page or of a document.

These five reads and writes share one question - «what does this page say now» - and one
scope (`sessions:write`, checked in the use cases). They were ten lines of keyword copying
apiece in the facade; a passthrough that restates a signature is a second signature to keep
in step, so they live with the module that decides what they mean.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ocrrag_core import BBox, OcrEffort

from .models import PageImage
from .policy import DEFAULT_PAGE_MAX_SIDE
from .principal import Principal
from .use_cases import pages as page_use_cases
from .views import (
    DocumentReview,
    IngestProgress,
    IngestReport,
    PageLayout,
    PageView,
    RegionReport,
    ReindexReport,
    RereadPageReport,
)

if TYPE_CHECKING:
    from .service import PipelineService


async def document_review(
    service: PipelineService, principal: Principal, document_id: str
) -> DocumentReview:
    return await page_use_cases.document_review(service, principal, document_id)


async def page_layout(
    service: PipelineService, principal: Principal, document_id: str, index: int
) -> PageLayout:
    return await page_use_cases.page_layout(service, principal, document_id, index)


async def put_page_layout(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    page: PageView,
    *,
    expected_revision: int,
) -> PageLayout:
    return await page_use_cases.put_page_layout(
        service, principal, document_id, index, page, expected_revision=expected_revision
    )


async def reindex_document(
    service: PipelineService, principal: Principal, document_id: str
) -> ReindexReport:
    return await page_use_cases.reindex_document(service, principal, document_id)


async def delete_page_layout(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    *,
    expected_revision: int,
) -> PageLayout:
    return await page_use_cases.delete_page_layout(
        service, principal, document_id, index, expected_revision=expected_revision
    )


async def recognize_region(
    service: PipelineService, principal: Principal, document_id: str, index: int, box: BBox
) -> RegionReport:
    return await page_use_cases.recognize_region(service, principal, document_id, index, box)


async def reread_page(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    effort: OcrEffort = "auto",
) -> RereadPageReport:
    return await page_use_cases.reread_page(service, principal, document_id, index, effort)


async def reread_document(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    *,
    progress: IngestProgress | None = None,
    effort: OcrEffort = "auto",
) -> IngestReport:
    return await page_use_cases.reread_document(
        service, principal, document_id, progress=progress, effort=effort
    )


async def page_image(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    *,
    max_side: int = DEFAULT_PAGE_MAX_SIDE,
) -> PageImage:
    return await page_use_cases.page_image(
        service, principal, document_id, index, max_side=max_side
    )


__all__ = [
    "delete_page_layout",
    "document_review",
    "page_image",
    "page_layout",
    "put_page_layout",
    "recognize_region",
    "reindex_document",
    "reread_document",
    "reread_page",
]
