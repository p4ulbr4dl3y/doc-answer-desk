"""Retrieval use cases: stored chunks, canonical pages, search-in-doc, and raw bytes.

These are the reads behind a citation or open document; they change when what a
citation or reader may open changes, not when a page is corrected or a document enters
the index.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from ocrrag_core import (
    ConfigError,
    Document,
    PermanentError,
    apply_page_versions,
    document_display_name,
    file_label,
    match_spans,
    matched_terms,
)
from ocrrag_lib_storage import UPLOAD_URI_PREFIX

from ..models import SourceBytes
from ..page_views import (
    document_outline,
    leading_title_for_pages,
    page_readings,
)
from ..policy import MAX_QUERY_CHARS, MAX_READ_CHUNKS, can_see, tenant_scope_owner
from ..principal import Principal
from ..search_views import DocumentFindMatch, DocumentFindResult
from ..views import DocumentChunk, DocumentChunks, DocumentPages, PageView
from .checks import _check_page
from .documents import _source_bytes

if TYPE_CHECKING:
    from ..service import PipelineService

log = logging.getLogger(__name__)


async def _has_scan(service: PipelineService, document: Document) -> bool:
    """Whether a document has a renderable original scan without forcing a render."""
    media = document.media_type
    if media != "application/pdf" and not media.startswith("image/"):
        return False
    if document.content_hash:
        path_for = getattr(service._blobs, "path_for", None)
        if callable(path_for):
            try:
                path = path_for(document.content_hash)
                if isinstance(path, Path) and await anyio.to_thread.run_sync(path.is_file):
                    return True
            except (ConfigError, OSError) as exc:
                log.debug("blob path check failed for %s: %s", document.id, exc)
        else:
            try:
                await service._blobs.read(document.content_hash)
                return True
            except (PermanentError, ConfigError, OSError) as exc:
                log.debug("blob read check failed for %s: %s", document.id, exc)
    if document.origin == "upload" or document.source.startswith(UPLOAD_URI_PREFIX):
        return False
    return bool(document.source)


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
    include_markup: bool = True,
    include_outline: bool = False,
) -> DocumentPages:
    """The canonical document: pages, typed blocks, scan flag, and optional document outline."""
    principal.require("search")
    if not document_id:
        raise ConfigError("document_id is empty")
    _check_page("page_from", page_from)
    _check_page("page_to", page_to)
    if page_from is not None and page_to is not None and page_to < page_from:
        raise ConfigError("page_to must be >= page_from")
    tenant_scope_owner(principal)
    stat = await service._pipeline.document_stat(document_id)
    if not can_see(principal, stat.attrs.get("owner") if stat is not None else None):
        return DocumentPages(namespace=service.namespace, document_id=document_id)
    full_needed = include_outline or (page_from is None and page_to is None)
    document = await service._pipeline.document(
        document_id,
        page_from=None if full_needed else page_from,
        page_to=None if full_needed else page_to,
    )
    if document is None:
        return DocumentPages(namespace=service.namespace, document_id=document_id)
    versions = await anyio.to_thread.run_sync(service._layouts.versions, document_id)
    document = apply_page_versions(document, versions)
    pages = tuple(
        PageView.from_page(page, include_markup=include_markup)
        for page in document.pages
        if (page_from is None or page.index >= page_from)
        and (page_to is None or page.index <= page_to)
    )
    display_name = document_display_name(
        document.title,
        document.heading,
        document.source_name,
        document.source,
        document.id,
        title_source=document.title_source,
    )
    if full_needed:
        outline, leading_title = document_outline(document.pages, display_name)
    else:
        outline = ()
        leading_title = (
            leading_title_for_pages(pages, display_name) if (page_from or 0) == 0 else ""
        )
    has_scan = await _has_scan(service, document)
    return DocumentPages(
        namespace=service.namespace,
        document_id=document.id,
        source=document.source,
        source_name=document.source_name,
        file_label=file_label(document.source),
        content_hash=document.content_hash,
        media_type=document.media_type,
        has_scan=has_scan,
        title=document.title,
        title_source=document.title_source,
        heading=document.heading,
        display_name=display_name,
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
        outline=outline,
        leading_title_block_id=leading_title,
    )


async def document_find(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    query: str,
) -> DocumentFindResult:
    """Find every match of `query` across all canonical pages of a document."""
    principal.require("search")
    if not document_id:
        raise ConfigError("document_id is empty")
    needle = query.strip()
    if not needle:
        return DocumentFindResult(namespace=service.namespace, document_id=document_id, query=query)
    if len(needle) > MAX_QUERY_CHARS:
        raise ConfigError(f"query must be at most {MAX_QUERY_CHARS} characters")
    tenant_scope_owner(principal)
    stat = await service._pipeline.document_stat(document_id)
    if not can_see(principal, stat.attrs.get("owner") if stat is not None else None):
        return DocumentFindResult(namespace=service.namespace, document_id=document_id, query=query)
    document = await service._pipeline.document(document_id)
    if document is None:
        return DocumentFindResult(namespace=service.namespace, document_id=document_id, query=query)
    versions = await anyio.to_thread.run_sync(service._layouts.versions, document_id)
    document = apply_page_versions(document, versions)
    display_name = document_display_name(
        document.title,
        document.heading,
        document.source_name,
        document.source,
        document.id,
        title_source=document.title_source,
    )
    pages = tuple(PageView.from_page(page, include_markup=False) for page in document.pages)
    _, leading_title = document_outline(document.pages, display_name)
    matches: list[DocumentFindMatch] = []
    terms_seen: dict[str, None] = {}
    total = 0
    for page in pages:
        used: dict[str, int] = {}
        for block in page.blocks:
            if block.kind == "decoration":
                continue
            if leading_title and page.index == 0 and block.block_id == leading_title:
                continue
            if block.type == "table" and block.tables:
                for table in block.tables:
                    base = block.block_id
                    seen = used.get(base, 0)
                    used[base] = seen + 1
                    eff_id = base if seen == 0 else f"{base}-{seen + 1}"
                    for row_idx, row in enumerate(table.rows):
                        row_hits = 0
                        for cell in row.cells:
                            spans = match_spans(cell.text, needle)
                            if spans:
                                row_hits += len(spans)
                                for term in matched_terms(cell.text, needle):
                                    terms_seen.setdefault(term, None)
                        if row_hits:
                            matches.append(
                                DocumentFindMatch(
                                    page=page.index,
                                    block_id=eff_id,
                                    row=row_idx,
                                    count=row_hits,
                                )
                            )
                            total += row_hits
                continue
            base = block.block_id
            seen = used.get(base, 0)
            used[base] = seen + 1
            eff_id = base if seen == 0 else f"{base}-{seen + 1}"
            spans = match_spans(block.text_plain, needle)
            if spans:
                for term in matched_terms(block.text_plain, needle):
                    terms_seen.setdefault(term, None)
                matches.append(
                    DocumentFindMatch(
                        page=page.index,
                        block_id=eff_id,
                        row=None,
                        count=len(spans),
                    )
                )
                total += len(spans)
    return DocumentFindResult(
        namespace=service.namespace,
        document_id=document_id,
        query=query,
        total=total,
        terms=tuple(sorted(terms_seen, key=len, reverse=True)),
        matches=tuple(matches),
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
