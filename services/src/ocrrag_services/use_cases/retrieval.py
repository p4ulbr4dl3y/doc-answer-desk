"""Retrieval use cases: stored chunks, canonical pages and the original bytes.

These are the reads behind a citation; they change when what a citation may open
changes, not when a page is corrected or a document enters the index.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
from ocrrag_core import ConfigError, apply_page_versions, document_display_name

from ..models import SourceBytes
from ..page_views import page_readings
from ..policy import MAX_READ_CHUNKS, can_see, tenant_scope_owner
from ..principal import Principal
from ..views import DocumentChunk, DocumentChunks, DocumentPages, PageView
from .checks import _check_page
from .documents import _source_bytes

if TYPE_CHECKING:
    from ..service import PipelineService


async def document_chunks(
    service: PipelineService,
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
    tenant_scope_owner(principal)
    if not can_see(principal, await _owner_of(service, document_id)):
        return DocumentChunks(namespace=service.namespace, document_id=document_id)
    window = await service._pipeline.document_chunks(
        document_id, page_from=page_from, page_to=page_to
    )
    if len(window.chunks) > MAX_READ_CHUNKS:
        raise ConfigError(
            f"window has {len(window.chunks)} chunks, at most {MAX_READ_CHUNKS}: "
            "narrow page_from/page_to"
        )
    return DocumentChunks(
        namespace=service.namespace,
        document_id=window.document_id,
        source=window.source,
        chunks=tuple(DocumentChunk.from_chunk(chunk) for chunk in window.chunks),
    )


async def document_pages(
    service: PipelineService,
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
    # The stat carries the total page count the store kept, so a window can be read
    # without losing the number the reader navigates (PERF-12).
    tenant_scope_owner(principal)
    stat = await service._pipeline.document_stat(document_id)
    if not can_see(principal, stat.attrs.get("owner") if stat is not None else None):
        return DocumentPages(namespace=service.namespace, document_id=document_id)
    document = await service._pipeline.document(document_id, page_from=page_from, page_to=page_to)
    if document is None:
        return DocumentPages(namespace=service.namespace, document_id=document_id)
    # The correction is applied on the way out, before a window is cut: a reader sees the
    # page as a person left it, and a citation opened after the edit does not show text
    # the document no longer says. Chunks catch up on the next ingest (ADR-0044).
    versions = await anyio.to_thread.run_sync(service._layouts.versions, document_id)
    document = apply_page_versions(document, versions)
    pages = tuple(
        PageView.from_page(page)
        for page in document.pages
        if (page_from is None or page.index >= page_from)
        and (page_to is None or page.index <= page_to)
    )
    return DocumentPages(
        namespace=service.namespace,
        document_id=document.id,
        source=document.source,
        source_name=document.source_name,
        content_hash=document.content_hash,
        media_type=document.media_type,
        title=document.title,
        title_source=document.title_source,
        heading=document.heading,
        # The name the reader sees, from the one rule. The document screen used to prefer
        # the OCR heading on its own and so renamed documents the corpus listed differently.
        display_name=document_display_name(
            document.title,
            document.heading,
            document.source_name,
            document.source,
            document.id,
            title_source=document.title_source,
        ),
        origin=document.origin,
        readings=tuple(
            reading
            for reading in page_readings(document)
            if (page_from is None or reading.index >= page_from)
            and (page_to is None or reading.index <= page_to)
        ),
        page_count=(
            stat.page_count if stat is not None and stat.page_count else len(document.pages)
        ),
        pages=pages,
    )


async def document_raw(
    service: PipelineService, principal: Principal, document_id: str
) -> SourceBytes:
    """The bytes the document was indexed from, with a type sniffed from the bytes.

    A viewer needs the original scan, not the OCR text. The media type is never taken
    from a name or a stored field: a `.pdf` that is really a ZIP is refused here just
    as on upload (ADR-0034).
    """
    principal.require("search")
    if not document_id:
        raise ConfigError("document_id is empty")
    data, media_type, digest = await _source_bytes(service, principal, document_id)
    return SourceBytes(
        document_id=document_id,
        data=data,
        media_type=media_type,
        content_hash=digest,
    )


async def _owner_of(service: PipelineService, document_id: str) -> str | None:
    """The stored owner of one document, or None when the store never saw it."""
    stat = await service._pipeline.document_stat(document_id)
    return stat.attrs.get("owner") if stat is not None else None
