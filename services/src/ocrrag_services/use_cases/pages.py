"""Page use cases: review, correction, re-reading, region OCR and page rasters.

Everything here works on one page of a stored document, which is why it changes for a
different reason than ingest or the corpus list.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import TYPE_CHECKING

import anyio
from ocrrag_core import (
    BBox,
    ConfigError,
    IngestEvent,
    OcrEffort,
    RawDoc,
    UnsupportedFormat,
    apply_page_versions,
    corrected_pages,
    page_fingerprint,
    stale_pages,
    versions_by_page,
)
from ocrrag_lib_layout import doubt_note, doubt_words, doubts_of
from ocrrag_lib_pdf import page_count, render_page
from ocrrag_lib_storage import PAGE_DPI, UPLOAD_URI_PREFIX, open_image

from ..models import PageImage
from ..policy import DEFAULT_PAGE_MAX_SIDE, MAX_PAGE_MAX_SIDE, OWNER_ATTR, tenant_scope_owner
from ..principal import Principal
from ..regions import crop_raster, place_blocks, raster_box
from ..views import (
    DocumentNotFound,
    DocumentReview,
    IngestReport,
    PageLayout,
    PageReviewView,
    PageView,
    RegionReport,
    ReindexReport,
    RereadPageReport,
    SourceGone,
    _box,
    _box_tuple,
)
from .checks import _check_range, _is_visible, _require_owner_or_admin, _visible_document
from .documents import _source_bytes

if TYPE_CHECKING:
    from ..service import PipelineService


async def document_review(
    service: PipelineService, principal: Principal, document_id: str
) -> DocumentReview:
    """The pages of one document a person should check, worst first.

    The rule is `ocrrag_lib_layout.review`: it mirrors the chunker and predicts the harm, so a
    dense single column is not listed. `checked` is every page the report looked at, so a
    client can say «6 из 168» without counting a second time.

    A correction is reflected here before it reaches search: the report is built from the
    pages a reader would see, not from the chunks.
    """
    principal.require("search")
    if not document_id:
        raise ConfigError("document_id is empty")
    tenant_scope_owner(principal)
    document = await service._pipeline.document(document_id)
    if not _is_visible(document, principal):
        return DocumentReview(namespace=service.namespace, document_id=document_id)
    versions = await anyio.to_thread.run_sync(service._layouts.versions, document_id)
    stale = stale_pages(document, versions)
    document = apply_page_versions(document, versions)
    revisions = {
        page: version.revision for page, version in versions_by_page(list(versions)).items()
    }
    found = {review.index: review for review in doubts_of(list(document.pages))}
    reviewed: list[PageReviewView] = []
    for page in document.pages:
        revision = revisions.get(page.index, 0)
        review = found.get(page.index)
        if page.index in stale:
            # The page was re-recognised into something else: its correction is not
            # shown and must not be presented as applied. It stays stored, and the
            # report says the page is doubtful again — which is the truth of the screen.
            revision = 0
        if revision == 0 and review is None:
            continue
        # A doubt describes the machine's reading, and a page a person has read has no
        # machine reading on screen any more. Keeping its doubts would leave the report
        # shouting «порядок» at a page somebody already fixed, which is how a report
        # stops being read. Such a page is here to be labelled, reopened and returned —
        # hence `revision`, not `reasons`.
        reviewed.append(
            PageReviewView(
                index=page.index,
                reasons=() if revision else (review.reasons if review else ()),
                words="" if revision or review is None else doubt_words(review.reasons),
                note="" if revision or review is None else doubt_note(review.reasons),
                revision=revision,
            )
        )
    return DocumentReview(
        namespace=service.namespace,
        document_id=document.id,
        pages=tuple(reviewed),
        checked=len(document.pages),
        corrected=len(corrected_pages(versions) & {page.index for page in document.pages}),
    )


async def page_layout(
    service: PipelineService, principal: Principal, document_id: str, index: int
) -> PageLayout:
    """One page's version: the revision a `PUT` must echo, and nothing more.

    The page itself comes from `/pages`, which already applies the correction. Sending
    the blocks twice would let two copies of one page disagree, so this route counts
    them instead.
    """
    principal.require("search")
    tenant_scope_owner(principal)
    document = _visible_document(
        principal, await service._pipeline.document(document_id), document_id
    )
    if not 0 <= index < len(document.pages):
        raise ConfigError(f"page {index} is outside 0..{len(document.pages) - 1}")
    versions = await anyio.to_thread.run_sync(service._layouts.versions, document_id)
    version = next(
        (item for item in reversed(versions) if item.page_index == index),
        None,
    )
    if version is None:
        return PageLayout(
            index=index,
            revision=0,
            blocks=len(document.pages[index].blocks),
            reindex_required=False,
        )
    return PageLayout(
        index=index,
        revision=version.revision,
        blocks=len(version.page.blocks),
        reindex_required=False,
        author=version.author,
    )


async def put_page_layout(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    page: PageView,
    *,
    expected_revision: int,
) -> PageLayout:
    """Store a corrected page (ADR-0044): `ingest` is the right, a version is the unit.

    A stale revision is a conflict, not an overwrite: two people correcting the same page
    is exactly the case where silently keeping the last write loses work. Nothing is
    re-chunked here — the page and every citation show the correction at once, and the
    chunks catch up on the next ingest, which `reindex_required` says out loud.
    """
    principal.require("ingest")
    tenant_scope_owner(principal)
    document = _visible_document(
        principal, await service._pipeline.document(document_id), document_id
    )
    _require_owner_or_admin(principal, document.attrs.get(OWNER_ATTR))
    if page.index != index:
        raise ConfigError(f"page index {page.index} does not match the path {index}")
    if not 0 <= index < len(document.pages):
        # A version for a page that does not exist would be accepted, counted in the
        # revision, and never applied: a correction that silently is not one.
        raise ConfigError(f"page {index} is outside 0..{len(document.pages) - 1}")
    stored = await anyio.to_thread.run_sync(
        lambda: service._layouts.put(
            document_id,
            page.to_page(),
            expected_revision=expected_revision,
            author=principal.subject,
            # The reading this version was written over, so a later re-recognition can
            # tell «this page was corrected» from «index 7 is now a different page».
            machine_hash=page_fingerprint(document.pages[index]),
        )
    )
    return PageLayout(
        index=stored.page_index,
        revision=stored.revision,
        blocks=len(stored.page.blocks),
        reindex_required=True,
        author=stored.author,
    )


async def reindex_document(
    service: PipelineService, principal: Principal, document_id: str
) -> ReindexReport:
    """Rebuild one document's chunks from the pages the store already holds (ADR-0044).

    The other half of a correction: the page and every citation change at once, and this
    is what makes the chunk rows say the same thing. It does not re-read the source, so
    it works for an upload whose bytes would only hash back to the document they came
    from, and it applies the human pages exactly as an ingest does.
    """
    principal.require("ingest")
    tenant_scope_owner(principal)
    document = _visible_document(
        principal, await service._pipeline.document(document_id), document_id
    )
    _require_owner_or_admin(principal, document.attrs.get(OWNER_ATTR))
    chunks = await service._pipeline.reindex_document(
        document_id, versions_for=lambda _id: service._layouts.versions(document_id)
    )
    return ReindexReport(namespace=service.namespace, document_id=document_id, chunks=chunks)


async def delete_page_layout(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    *,
    expected_revision: int,
) -> PageLayout:
    """Return a page to the machine's reading: the version goes, the audit line stays."""
    principal.require("ingest")
    tenant_scope_owner(principal)
    document = _visible_document(
        principal, await service._pipeline.document(document_id), document_id
    )
    _require_owner_or_admin(principal, document.attrs.get(OWNER_ATTR))
    await anyio.to_thread.run_sync(
        lambda: service._layouts.delete(document_id, index, expected_revision=expected_revision)
    )
    # The page on screen is the machine's again, so counting it is the machine's answer:
    # «0 blocks» and «author rev 3» were both claims about a page that no longer exists.
    blocks = len(document.pages[index].blocks) if 0 <= index < len(document.pages) else 0
    return PageLayout(
        index=index,
        revision=0,
        blocks=blocks,
        reindex_required=True,
    )


async def recognize_region(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    box: BBox,
) -> RegionReport:
    """Read one rectangle of a page with the OCR engine. Nothing is written.

    The rectangle arrives in the page's own units — the ones `/pages` reports and a `PUT`
    expects — and comes back the same way, so an editor can append the blocks to the page
    it is fixing. Rendering, cropping and the model call all happen here: the browser
    never sends pixels, and the engine never learns that its page was cut out of one.

    `ingest` is the scope: this is OCR work, and its only use is a page someone is about
    to write. An engine that cannot read a raster answers with its own failure — a
    replay-based rig says so instead of returning nothing.
    """
    principal.require("ingest")
    if not document_id:
        raise ConfigError("document_id is empty")
    if index < 0:
        raise ConfigError(f"page index must be >= 0, got {index}")
    tenant_scope_owner(principal)
    document = _visible_document(
        principal, await service._pipeline.document(document_id), document_id
    )
    _require_owner_or_admin(principal, document.attrs.get(OWNER_ATTR))
    if index >= len(document.pages):
        # The same answer the image route gives: a page that is not there is not a
        # malformed request, it is a missing page.
        raise DocumentNotFound(f"document {document_id!r} has no page {index}")
    page = document.pages[index]
    if page.width <= 0 or page.height <= 0:
        raise ConfigError(f"page {index} of {document_id!r} has no size to crop")

    data, media_type, _ = await _source_bytes(service, principal, document_id)
    # The largest raster the viewer ever makes: a region is worth reading at full detail,
    # or a figure's labels come back as the smudge they look like at page scale.
    png = await anyio.to_thread.run_sync(_render_png, data, media_type, index, MAX_PAGE_MAX_SIDE)
    size = await anyio.to_thread.run_sync(lambda: open_image(png).size)
    page_size = (page.width, page.height)
    wanted = raster_box(_box_tuple(box), page_size=page_size, raster=size)
    cropped, clipped = await anyio.to_thread.run_sync(crop_raster, png, wanted)
    region = await service._pipeline.recognize_page(cropped, uri=f"{document_id}:p{index}")
    blocks = place_blocks(
        region,
        box=clipped,
        raster=size,
        page_size=(int(page.width), int(page.height)),
        prefix=f"{document_id[:8]}-p{index}",
    )
    return RegionReport(
        namespace=service.namespace,
        document_id=document_id,
        index=index,
        box=_box(clipped, page_size=page_size, raster=size),
        blocks=blocks,
    )


async def reread_page(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    effort: OcrEffort = "auto",
) -> RereadPageReport:
    """Read one page again and keep the rest of the document as it is (ADR-0044).

    `effort="thorough"` asks the engine for its best reading instead of its own choice
    (ADR-0094); a build whose engine has none refuses, it does not quietly read as usual.

    A whole document is the wrong unit for a repair: a page the engine mangled into one
    block costs one OCR call to fix, not 167. What comes back is the machine's reading of
    that page — the correction layer is re-applied by the same write path, and the chunks
    are rebuilt so search says the same thing.

    A page a person corrected is refused, not overwritten: replacing the machine reading
    under a version invalidates the version (its fingerprint no longer matches), which
    would silently drop a person's work out of the index. The way back is the one the
    screen already offers — return the machine's layout, then read again.
    """
    principal.require("ingest")
    if not document_id:
        raise ConfigError("document_id is empty")
    if index < 0:
        raise ConfigError(f"page index must be >= 0, got {index}")
    tenant_scope_owner(principal)
    document = _visible_document(
        principal, await service._pipeline.document(document_id), document_id
    )
    _require_owner_or_admin(principal, document.attrs.get(OWNER_ATTR))
    if index >= len(document.pages):
        raise DocumentNotFound(f"document {document_id!r} has no page {index}")
    versions = await anyio.to_thread.run_sync(service._layouts.versions, document_id)
    if index in corrected_pages(versions):
        raise ConfigError("страница исправлена человеком: сначала верните машинную разметку")
    data, media_type, _ = await _source_bytes(service, principal, document_id)
    png = await anyio.to_thread.run_sync(_render_png, data, media_type, index, MAX_PAGE_MAX_SIDE)
    result = await service._pipeline.reread_page(
        document_id,
        index,
        png,
        uri=f"{document_id}:p{index}",
        versions_for=lambda _id: service._layouts.versions(document_id),
        effort=effort,
    )
    page = next(page for page in result.document.pages if page.index == index)
    return RereadPageReport(
        namespace=service.namespace,
        document_id=document_id,
        index=index,
        blocks=page.blocks,
        chunks=len(result.chunks),
    )


async def reread_document(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    *,
    progress: Callable[[IngestEvent], None] | None = None,
    effort: OcrEffort = "auto",
) -> IngestReport:
    """Read every page of one stored document again, over the bytes it was built from.

    `effort="thorough"` (ADR-0094) is a person overruling the engine's routing for this
    document: every page the engine has to *read* goes to its best model.

    The reason this exists: the engine changed (a new model, a better prompt) and the
    index should say what the engine says now — without losing a single page a person
    took over. Hence `keep_corrected`: the pages a human corrected are not the machine's
    to replace, and they keep the reading their version was written over, so the versions
    stay applicable instead of going stale-and-dropped.

    It is the ingest path with the stored document as the "previous reading" — one write
    path, one announcement of what was left alone. Long enough to be a job, never a
    request: the caller that needs one page uses `reread_page`.
    """
    principal.require("ingest")
    if not document_id:
        raise ConfigError("document_id is empty")
    tenant_scope_owner(principal)
    previous = _visible_document(
        principal, await service._pipeline.document(document_id), document_id
    )
    _require_owner_or_admin(principal, previous.attrs.get(OWNER_ATTR))
    data, media_type, digest = await _source_bytes(service, principal, document_id)
    raw = RawDoc(
        uri=previous.source or f"{UPLOAD_URI_PREFIX}{digest}",
        data=data,
        media_type=media_type,
        content_hash=previous.content_hash or digest,
        effort=effort,
    )
    result = await service._pipeline.ingest_document(
        raw,
        # A name a person chose is data; an OCR heading may improve with a new engine.
        title=previous.title if previous.title_source == "uploader" else "",
        attrs=previous.attrs,
        source_name=previous.source_name,
        origin=previous.origin,
        progress=progress,
        versions_for=lambda _id: service._layouts.versions(document_id),
        keep_corrected=previous,
    )
    return IngestReport.from_result(result)


async def page_image(
    service: PipelineService,
    principal: Principal,
    document_id: str,
    index: int,
    *,
    max_side: int = DEFAULT_PAGE_MAX_SIDE,
) -> PageImage:
    """One rasterised page, cached by source hash, page index and long side.

    `index` is zero-based and checked against the real page count before anything is
    rendered, so a caller cannot make the server rasterise a page that does not exist.
    A page that was already viewed is a disk read; a new one is rendered once and
    stored, even when two viewers ask at the same time.
    """
    principal.require("search")
    if not document_id:
        raise ConfigError("document_id is empty")
    if index < 0:
        raise ConfigError(f"page index must be >= 0, got {index}")
    tenant_scope_owner(principal)
    _check_range("max_side", max_side, 1, MAX_PAGE_MAX_SIDE)
    data, media_type, digest = await _source_bytes(service, principal, document_id)
    try:
        count = await anyio.to_thread.run_sync(page_count, data, media_type)
    except UnsupportedFormat as exc:
        raise SourceGone(f"document {document_id!r} is not a scan") from exc
    if index >= count:
        raise DocumentNotFound(f"document {document_id!r} has no page {index}")
    cached = await service._pages.get(digest, index, max_side)
    if cached is None:
        cached = await anyio.to_thread.run_sync(_render_page, data, media_type, index, max_side)
        await service._pages.put(digest, index, max_side, cached)
    return PageImage(
        document_id=document_id,
        index=index,
        data=cached,
        max_side=max_side,
        content_hash=digest,
    )


def _render_png(data: bytes, media_type: str, index: int, max_side: int) -> bytes:
    """Render one page as the engine's raster: PNG, uncropped, no re-encode.

    The bytes never leave the server, so the viewer's WebP is the wrong shape here — and
    a lossy re-encode would be a second distortion between the scan and the model.
    `render_page` opens the document and rasterises only this page, so the cost does not
    grow with the pages before it.
    """
    try:
        page = render_page(
            data, media_type=media_type, index=index, dpi=PAGE_DPI, max_side=max_side
        )
    except IndexError as exc:
        raise SourceGone(f"the source has no renderable page {index}") from exc
    return page.png


def _render_page(data: bytes, media_type: str, index: int, max_side: int) -> bytes:
    """Render one page and re-encode it once; the cache stores this exact byte string."""
    png = _render_png(data, media_type, index, max_side)
    image = open_image(png)
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=80, method=4)
    return buffer.getvalue()
