"""Page routes: the canonical document, corrections, a rectangle read, scans and re-reads."""

from __future__ import annotations

from typing import Annotated

from litestar import Request, Response, delete, get, post, put
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.exceptions import HTTPException
from litestar.params import Body, FromPath, Parameter
from ocrrag_core import BBox, UnsupportedFormat
from ocrrag_services import (
    DEFAULT_PAGE_MAX_SIDE,
    MAX_PAGE_MAX_SIDE,
    MAX_QUERY_CHARS,
    BlockView,
    DocumentFindResult,
    DocumentPages,
    DocumentReview,
    PageLayout,
    PageView,
    Principal,
    RegionReport,
    RereadPageReport,
    TableView,
)

from ..openapi import PAGE_ERRORS, SCAN_ERRORS
from ..schemas import (
    BlockResponse,
    CellResponse,
    PageLayoutRequest,
    PageResponse,
    PagesResponse,
    RegionRequest,
    RowResponse,
    TableResponse,
)
from .common import DocumentId, Effort, etag_matches

# The bytes behind a page or a file are addressed by their content hash, so a browser copy
# can never describe another document; `private` keeps a shared proxy from mixing callers.
CACHEABLE = "private, max-age=31536000, immutable"

_PageIndex = Annotated[int, FromPath[int], Parameter(ge=0)]


@get("/documents/{document_id:str}/pages", responses=PAGE_ERRORS)
async def document_pages(
    document_id: DocumentId,
    principal: NamedDependency[Principal],
    state: State,
    page_from: Annotated[int | None, Parameter(ge=0)] = None,
    page_to: Annotated[int | None, Parameter(ge=0)] = None,
    include_markup: Annotated[bool, Parameter()] = True,
    include_outline: Annotated[bool, Parameter()] = False,
) -> PagesResponse:
    """The canonical document: pages, typed blocks and tables, not chunks.

    A reader wants the text OCR saw, not a retrieval window: chunks overlap and cut
    tables at their boundaries. The window is the same zero-based, inclusive range
    `chunks` accepts, so a citation link keeps pointing at the right pages. An unknown
    document is an empty page list, never a 404 (ADR-0031).
    """
    view = await state.service.document_pages(
        principal,
        document_id,
        page_from=page_from,
        page_to=page_to,
        include_markup=include_markup,
        include_outline=include_outline,
    )
    return _pages_response(view)


@get("/documents/{document_id:str}/find", responses=PAGE_ERRORS)
async def document_find(
    document_id: DocumentId,
    principal: NamedDependency[Principal],
    state: State,
    q: Annotated[str, Parameter(max_length=MAX_QUERY_CHARS)] = "",
) -> DocumentFindResult:
    """Search for `q` across all canonical pages of a single document."""
    return await state.service.document_find(principal, document_id, q)


@get("/documents/{document_id:str}/review", responses=PAGE_ERRORS)
async def document_review(
    document_id: DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> DocumentReview:
    """The pages of this document a person should check, with the reason and the revision.

    A queue, not a report of everything: the rule predicts the harm a fallback reading does,
    so «no band» on a dense single column is not listed. `revision` is what a `PUT` must echo
    back — 0 while the page is still the machine's.
    """
    return await state.service.document_review(principal, document_id)


@get("/documents/{document_id:str}/pages/{index:int}/layout", responses=PAGE_ERRORS)
async def page_layout(
    document_id: DocumentId,
    index: _PageIndex,
    principal: NamedDependency[Principal],
    state: State,
) -> PageLayout:
    """One page's revision: what an editor must echo back, and whether the page is human.

    The blocks are not repeated here — `/pages` already returns the corrected page, and two
    copies of one page are two chances to disagree.
    """
    return await state.service.page_layout(principal, document_id, index)


@put("/documents/{document_id:str}/pages/{index:int}/layout", responses=PAGE_ERRORS)
async def put_page_layout(
    document_id: DocumentId,
    index: _PageIndex,
    data: Annotated[
        PageLayoutRequest,
        Body(description="The page as the reader left it, and the revision they saw"),
    ],
    principal: NamedDependency[Principal],
    state: State,
) -> PageLayout:
    """Store a corrected page: the interpretation layer, never a chunk (ADR-0044).

    The page is a whole version, not a patch, because re-recognition renumbers blocks. A
    stale `expected_revision` is `409`: two people correcting one page is exactly where the
    last write silently wins. Chunks are rebuilt on the next ingest; `reindex_required` says
    so instead of pretending search already knows.
    """
    return await state.service.put_page_layout(
        principal,
        document_id,
        index,
        data.page.to_view(),
        expected_revision=data.expected_revision,
    )


@delete(
    "/documents/{document_id:str}/pages/{index:int}/layout", status_code=200, responses=PAGE_ERRORS
)
async def delete_page_layout(
    document_id: DocumentId,
    index: _PageIndex,
    principal: NamedDependency[Principal],
    state: State,
    expected_revision: Annotated[int, Parameter(ge=0)],
) -> PageLayout:
    """Return the page to the machine's reading; the audit line stays."""
    return await state.service.delete_page_layout(
        principal, document_id, index, expected_revision=expected_revision
    )


@post(
    "/documents/{document_id:str}/pages/{index:int}/recognize",
    status_code=200,
    responses=PAGE_ERRORS,
)
async def recognize_region(
    document_id: DocumentId,
    index: _PageIndex,
    data: Annotated[
        RegionRequest,
        Body(description="The rectangle to read, in the page's own units"),
    ],
    principal: NamedDependency[Principal],
    state: State,
) -> RegionReport:
    """Read one rectangle of a page — the figure whose labels nobody read (ADR-0044).

    A `POST` that writes nothing: the answer is text a person has not accepted yet, and it
    becomes part of the page only through `PUT …/layout`. It needs `ingest` (OCR work for a
    page someone is about to write) and `search` (the answer is document text, and a token
    allowed to index is not automatically allowed to read the corpus).
    """
    principal.require("search")
    box = BBox(x0=data.box[0], y0=data.box[1], x1=data.box[2], y1=data.box[3])
    return await state.service.recognize_region(principal, document_id, index, box)


@post(
    "/documents/{document_id:str}/pages/{index:int}/reread", status_code=200, responses=PAGE_ERRORS
)
async def reread_page(
    document_id: DocumentId,
    index: _PageIndex,
    principal: NamedDependency[Principal],
    state: State,
    effort: Effort = "auto",
) -> RereadPageReport:
    """Read one page again and replace only that page's machine reading (ADR-0044).

    No body: the page and its scan name everything the call needs. `effort=thorough` asks
    for the engine's best reading instead of its own choice (ADR-0094), and is a `400`
    on a pipeline whose `/v1/info` says `ocr_thorough: false`. A page a person corrected
    is refused (`400`) — the machine reading under a correction is what its fingerprint
    vouches for — and a page that is not there is a `404`, like the image route.

    Why a request and not a job: this is one OCR call. The whole document is the slow thing,
    and that one is a job. Scopes `ingest` and `search`: the call rewrites the machine's
    reading and returns its text, so a token that may only index must not use it to read.
    """
    principal.require("search")
    return await state.service.reread_page(principal, document_id, index, effort)


@get("/documents/{document_id:str}/pages/{index:int}/image", responses=SCAN_ERRORS)
async def document_page_image(
    request: Request,
    document_id: DocumentId,
    index: _PageIndex,
    principal: NamedDependency[Principal],
    state: State,
    max_side: Annotated[int, Parameter(ge=64, le=MAX_PAGE_MAX_SIDE)] = DEFAULT_PAGE_MAX_SIDE,
) -> Response[bytes]:
    """One page as WebP, fetched by the client with its token (ADR-0034).

    The bytes are addressed by the source hash, page index and long side, so the response
    can live in the browser cache forever: the same URL can never describe another image.
    `private` keeps a shared proxy from serving one caller's scan to another, and a matching
    `If-None-Match` answers `304` instead of sending the same bytes again.
    """
    image = await state.service.page_image(principal, document_id, index, max_side=max_side)
    etag = _page_etag(image.content_hash, image.index, image.max_side)
    headers = {
        "ETag": etag,
        "Cache-Control": CACHEABLE,
        "X-Content-Type-Options": "nosniff",
    }
    if etag_matches(request, etag):
        return Response(content=b"", status_code=304, headers=headers)
    return Response(content=image.data, media_type=image.media_type, headers=headers)


@get("/documents/{document_id:str}/raw", responses=SCAN_ERRORS)
async def document_raw(
    request: Request,
    document_id: DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> Response[bytes]:
    """The original file behind a document, served inline and never re-encoded.

    The type comes from the bytes, not the name: a PDF is a PDF only when it starts with
    `%PDF-`. Anything else is `415` rather than a guess that a browser executes. The ETag is
    the content hash, so a caller that already has these bytes is answered `304`.
    """
    try:
        raw = await state.service.document_raw(principal, document_id)
        if raw.media_type not in (
            "application/pdf",
            "image/png",
            "image/jpeg",
            "image/webp",
            "image/tiff",
            "image/bmp",
            "image/gif",
        ):
            raise UnsupportedFormat(f"the original bytes are {raw.media_type}, not a scan")
    except UnsupportedFormat as exc:
        raise HTTPException(
            status_code=415,
            detail="the original bytes are not a PDF, PNG or JPEG",
        ) from exc
    etag = f'"{raw.content_hash}"'
    headers = {
        "ETag": etag,
        "Cache-Control": CACHEABLE,
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
    }
    if etag_matches(request, etag):
        return Response(content=b"", status_code=304, headers=headers)
    return Response(content=raw.data, media_type=raw.media_type, headers=headers)


def _page_etag(content_hash: str, index: int, max_side: int) -> str:
    """A strong tag: the three values that make a page unique, in one quoted string."""
    return f'"{content_hash}-p{index}-{max_side}"'


def _pages_response(view: DocumentPages) -> PagesResponse:
    """Service view -> wire shape: one conversion, so the two cannot drift field by field."""
    return PagesResponse(
        namespace=view.namespace,
        document_id=view.document_id,
        source=view.source,
        source_name=view.source_name,
        file_label=view.file_label,
        content_hash=view.content_hash,
        media_type=view.media_type,
        has_scan=view.has_scan,
        title=view.title,
        title_source=view.title_source,
        heading=view.heading,
        origin=view.origin,
        page_count=view.page_count,
        pages=tuple(_page_response(page) for page in view.pages),
        outline=view.outline,
        leading_title_block_id=view.leading_title_block_id,
        display_name=view.display_name,
        readings=view.readings,
    )


def _page_response(page: PageView) -> PageResponse:
    return PageResponse(
        index=page.index,
        width=page.width,
        height=page.height,
        blocks=tuple(_block_response(block) for block in page.blocks),
    )


def _block_response(block: BlockView) -> BlockResponse:
    return BlockResponse(
        block_id=block.block_id,
        type=block.type,
        text=block.text,
        text_plain=block.text_plain,
        bbox=list(block.bbox) if block.bbox is not None else None,
        tables=tuple(_table_response(table) for table in block.tables),
        kind=block.kind,
        tight=block.tight,
    )


def _table_response(table: TableView) -> TableResponse:
    return TableResponse(
        rows=tuple(
            RowResponse(
                cells=tuple(
                    CellResponse(
                        text=cell.text,
                        rowspan=cell.rowspan,
                        colspan=cell.colspan,
                        header=cell.header,
                        numeric=cell.numeric,
                    )
                    for cell in row.cells
                )
            )
            for row in table.rows
        ),
        has_header=table.has_header,
        total_rows=table.total_rows,
        column_aligns=table.column_aligns,
        column_kinds=table.column_kinds,
        slack_column=table.slack_column,
    )
