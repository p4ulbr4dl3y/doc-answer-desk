"""Reading one document's text: its pages, its chunks, its source bytes, in-document find.

Four reads that answer «what is in this document» for the reader that already opened it,
as opposed to the corpus list, which answers «which documents are there». The page range is
the reader's, the document is ours.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .models import SourceBytes
from .principal import Principal
from .use_cases import retrieval as retrieval_use_case
from .views import DocumentChunks, DocumentFindResult, DocumentPages

if TYPE_CHECKING:
    from .service import PipelineService


async def document_chunks(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    *,
    page_from: int | None = None,
    page_to: int | None = None,
) -> DocumentChunks:
    """The chunks a quotation points into, optionally narrowed to a range of pages."""
    return await retrieval_use_case.document_chunks(
        service, principal, document_id, page_from=page_from, page_to=page_to
    )


async def document_pages(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    *,
    page_from: int | None = None,
    page_to: int | None = None,
    include_markup: bool = True,
    include_outline: bool = False,
) -> DocumentPages:
    """The pages themselves, so a quotation can be read in place (ADR-0096)."""
    return await retrieval_use_case.document_pages(
        service,
        principal,
        document_id,
        page_from=page_from,
        page_to=page_to,
        include_markup=include_markup,
        include_outline=include_outline,
    )


async def document_find(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    query: str,
) -> DocumentFindResult:
    """Search for `query` across all canonical pages of a single document."""
    return await retrieval_use_case.document_find(service, principal, document_id, query)


async def document_raw(
    service: PipelineService, principal: Principal, document_id: str
) -> SourceBytes:
    """The file as it arrived, for a reader who wants the scan and not the reading."""
    return await retrieval_use_case.document_raw(service, principal, document_id)


__all__ = ["document_chunks", "document_find", "document_pages", "document_raw"]
