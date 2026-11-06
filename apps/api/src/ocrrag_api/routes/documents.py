"""Document routes: listing, upload, metadata, chunks, pages, corrections and re-reads."""

from __future__ import annotations

from typing import Annotated, Literal

from litestar import Response, delete, get, patch, post, put
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.enums import RequestEncodingType
from litestar.exceptions import HTTPException
from litestar.params import Body, FromPath, JSONBody, Parameter
from ocrrag_core import BBox, PermanentError, UnsupportedFormat
from ocrrag_services import (
    DEFAULT_PAGE_MAX_SIDE,
    DEFAULT_PAGE_SIZE,
    MAX_CORPUS_QUERY_CHARS,
    MAX_PAGE_MAX_SIDE,
    MAX_PAGE_SIZE,
    MAX_UPLOAD_BYTES,
    ORIGIN_TOKENS,
    BlockView,
    DeleteReport,
    DocumentInfo,
    DocumentPages,
    DocumentReview,
    PageLayout,
    PageView,
    Principal,
    RegionReport,
    ReindexReport,
    RereadPageReport,
    TableView,
    parse_attr_pair,
)

from ..schemas import (
    BlockResponse,
    CellResponse,
    ChunksResponse,
    DocumentMetaRequest,
    DocumentsResponse,
    IngestAccepted,
    PageLayoutRequest,
    PageResponse,
    PagesResponse,
    RegionRequest,
    RowResponse,
    TableResponse,
    UploadForm,
)

_DocumentId = Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)]


@get("/documents")
async def documents(
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    after: Annotated[str | None, Parameter(max_length=128)] = None,
    q: Annotated[str | None, Parameter(max_length=MAX_CORPUS_QUERY_CHARS)] = None,
    sort: Annotated[Literal["id", "title", "pages", "chunks"], Parameter()] = "id",
    # The tokens are listed from `ORIGIN_TOKENS`, so the schema and the server agree by
    # construction; the values themselves are checked in the use case, where the
    # difference between "any of" and "all of" also lives.
    origin: Annotated[
        tuple[str, ...], Parameter(description=f"Any of: {', '.join(ORIGIN_TOKENS)}.")
    ] = (),
    attrs: Annotated[
        tuple[str, ...], Parameter(description="Each `key=value`; all of them must match.")
    ] = (),
) -> DocumentsResponse:
    """Indexed documents, one page at a time: the values a `document_ids` filter accepts.

    `q` filters by title, file name, source or OCR heading; `sort` orders the filtered set
    before the cursor. `origin` repeats (`?origin=upload&origin=path`, any of) and `attrs`
    repeats as `key=value` (all of: `?attrs=collection%3D2026&attrs=year%3D2026`). All four
    are applied server-side, so a filter over a large corpus does not silently stop at the
    first page the client happened to load, and `total` counts what the filter leaves.

    The origin tokens include `unknown` for documents whose ingest recorded no provenance.
    An unknown token, a malformed `key=value` or a provenance key is a 400: a link that
    names a chip nobody is allowed to see must not quietly answer with the whole corpus.
    """
    wanted = tuple(parse_attr_pair(raw) for raw in attrs)
    page = await state.service.document_page(
        principal,
        limit=limit,
        after=after,
        q=q,
        sort=sort,
        origins=origin,
        attrs=wanted,
    )
    return DocumentsResponse(
        namespace=page.namespace,
        documents=page.documents,
        total=page.total,
        next_after=page.next_after,
        facets=page.facets,
    )


@post("/documents", status_code=202)
async def upload_document(
    data: Annotated[UploadForm, Body(media_type=RequestEncodingType.MULTI_PART)],
    principal: NamedDependency[Principal],
    state: State,
) -> IngestAccepted:
    """Upload one PDF, PNG or JPEG and queue its OCR.

    The body is multipart: `file` is required; `title` is an optional name typed by the
    uploader. The bytes are content-addressed and persisted before the 202, so a restart
    or a retried request cannot lose a file the client already sent. Ingest itself runs as
    a durable job, because OCR takes minutes on a phone scan (ADR-0033).
    """
    principal.require("ingest")
    try:
        # Read one byte past the limit: enough to refuse without buffering a huge body.
        body = await data.file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await data.file.close()
    if len(body) > MAX_UPLOAD_BYTES:
        raise PermanentError(f"upload is larger than {MAX_UPLOAD_BYTES} bytes")
    staged = await state.service.stage_upload(principal, name=data.file.filename, data=body)
    job = await state.jobs.submit(
        principal,
        upload_id=staged.upload_id,
        upload_name=staged.name,
        upload_title=data.title,
    )
    return IngestAccepted(job_id=job.id, state=job.state)


@patch("/documents/{document_id:str}", status_code=200)
async def update_document_meta(
    document_id: _DocumentId,
    data: JSONBody[DocumentMetaRequest],
    principal: NamedDependency[Principal],
    state: State,
) -> DocumentInfo:
    """Rename a document and set or remove its tags, without re-ingesting it.

    `attrs` is a merge: only the named keys change, and an empty value removes a tag. The
    response is the fresh corpus row, so a client updates its list without a refetch. A
    stale id is a 404, like delete: a metadata edit that silently applied to nothing would
    look like a save.
    """
    return await state.service.update_document_meta(
        principal, document_id, title=data.title, attrs=data.attrs
    )


@delete("/documents/{document_id:str}", status_code=200)
async def delete_document(
    document_id: _DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> DeleteReport:
    """Remove a document from the index and from the reader.

    A hard delete: the API answers 404 when the id is not indexed, so a stale link or a
    typo is visible instead of silently succeeding. Citations in old sessions keep their
    stored snippet (ADR-0033).
    """
    return await state.service.delete_document(principal, document_id)


@post("/documents/{document_id:str}/reindex", status_code=200)
async def reindex_document(
    document_id: _DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> ReindexReport:
    """Rebuild one document's chunks from its stored pages, corrections included.

    A correction edits the page and every citation at once; the chunk rows are the part of
    the document that has to be rebuilt. Re-reading the source would not help an upload —
    the same bytes hash to the document that is already indexed — so this reads the pages
    the store holds and writes the chunks again. `ingest` is the right, like any write.
    """
    return await state.service.reindex_document(principal, document_id)


@get("/documents/{document_id:str}/chunks")
async def document_chunks(
    document_id: _DocumentId,
    principal: NamedDependency[Principal],
    state: State,
    page_from: Annotated[int | None, Parameter(ge=0)] = None,
    page_to: Annotated[int | None, Parameter(ge=0)] = None,
) -> ChunksResponse:
    """The text behind a citation: one page window, or the document when unbounded.

    A window selects chunks whose page span overlaps it, so a citation on page 7 shows the
    whole page rather than only the chunk that starts there. An unknown document is an
    empty window: a stale citation is not a client error.
    """
    window = await state.service.document_chunks(
        principal, document_id, page_from=page_from, page_to=page_to
    )
    return ChunksResponse(
        namespace=window.namespace,
        document_id=window.document_id,
        source=window.source,
        chunks=window.chunks,
    )


@get("/documents/{document_id:str}/pages")
async def document_pages(
    document_id: _DocumentId,
    principal: NamedDependency[Principal],
    state: State,
    page_from: Annotated[int | None, Parameter(ge=0)] = None,
    page_to: Annotated[int | None, Parameter(ge=0)] = None,
) -> PagesResponse:
    """The canonical document: pages, typed blocks and tables, not chunks.

    A reader wants the text OCR saw, not a retrieval window: chunks overlap and cut
    tables at their boundaries. The window is the same zero-based, inclusive range
    `chunks` accepts, so a citation link keeps pointing at the right pages. An unknown
    document is an empty page list, never a 404 (ADR-0031).
    """
    view = await state.service.document_pages(
        principal, document_id, page_from=page_from, page_to=page_to
    )
    return _pages_response(view)


@get("/documents/{document_id:str}/review")
async def document_review(
    document_id: _DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> DocumentReview:
    """The pages of this document a person should check, with the reason and the revision.

    A queue, not a report of everything: the rule predicts the harm a fallback reading does,
    so «no band» on a dense single column is not listed. `revision` is what a `PUT` must echo
    back — 0 while the page is still the machine's.
    """
    return await state.service.document_review(principal, document_id)


@get("/documents/{document_id:str}/pages/{index:int}/layout")
async def page_layout(
    document_id: _DocumentId,
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
) -> PageLayout:
    """One page's revision: what an editor must echo back, and whether the page is human.

    The blocks are not repeated here — `/pages` already returns the corrected page, and two
    copies of one page are two chances to disagree.
    """
    return await state.service.page_layout(principal, document_id, index)


@put("/documents/{document_id:str}/pages/{index:int}/layout")
async def put_page_layout(
    document_id: _DocumentId,
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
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
        data.page,
        expected_revision=data.expected_revision,
    )


@delete("/documents/{document_id:str}/pages/{index:int}/layout", status_code=200)
async def delete_page_layout(
    document_id: _DocumentId,
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
    expected_revision: Annotated[int, Parameter(ge=0)],
) -> PageLayout:
    """Return the page to the machine's reading; the audit line stays."""
    return await state.service.delete_page_layout(
        principal, document_id, index, expected_revision=expected_revision
    )


@post("/documents/{document_id:str}/pages/{index:int}/recognize", status_code=200)
async def recognize_region(
    document_id: _DocumentId,
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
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


@post("/documents/{document_id:str}/pages/{index:int}/reread", status_code=200)
async def reread_page(
    document_id: _DocumentId,
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
) -> RereadPageReport:
    """Read one page again and replace only that page's machine reading (ADR-0044).

    No body: the page and its scan name everything the call needs. A page a person corrected
    is refused (`400`) — the machine reading under a correction is what its fingerprint
    vouches for — and a page that is not there is a `404`, like the image route.

    Why a request and not a job: this is one OCR call. The whole document is the slow thing,
    and that one is a job. Scopes `ingest` and `search`: the call rewrites the machine's
    reading and returns its text, so a token that may only index must not use it to read.
    """
    principal.require("search")
    return await state.service.reread_page(principal, document_id, index)


@post("/documents/{document_id:str}/reread", status_code=202)
async def reread_document(
    document_id: _DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> IngestAccepted:
    """Queue a re-read of every page of one document; human pages are left alone.

    The engine may have changed and the index should say what it says now. A document is
    168 OCR calls, so this is a durable job like an upload; the pages a person corrected are
    not re-read, and the job reports how many it kept.
    """
    # Authorize before looking anything up: a 404 for a document the caller may not read is
    # an oracle, and a 403 for a missing one is not.
    principal.require("ingest")
    label = await state.service.document_label(document_id)
    job = await state.jobs.submit(principal, reread_id=document_id, reread_label=label)
    return IngestAccepted(job_id=job.id, state=job.state)


@get("/documents/{document_id:str}/pages/{index:int}/image")
async def document_page_image(
    document_id: _DocumentId,
    index: Annotated[int, FromPath[int], Parameter(ge=0)],
    principal: NamedDependency[Principal],
    state: State,
    max_side: Annotated[int, Parameter(ge=64, le=MAX_PAGE_MAX_SIDE)] = DEFAULT_PAGE_MAX_SIDE,
) -> Response[bytes]:
    """One page as WebP, fetched by the client with its token (ADR-0034).

    The bytes are addressed by the source hash, page index and long side, so the response
    can live in the browser cache forever: the same URL can never describe another image.
    `private` keeps a shared proxy from serving one caller's scan to another.
    """
    image = await state.service.page_image(principal, document_id, index, max_side=max_side)
    return Response(
        content=image.data,
        media_type=image.media_type,
        headers={
            "ETag": _page_etag(image.content_hash, image.index, image.max_side),
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@get("/documents/{document_id:str}/raw")
async def document_raw(
    document_id: _DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> Response[bytes]:
    """The original file behind a document, served inline and never re-encoded.

    The type comes from the bytes, not the name: a PDF is a PDF only when it starts with
    `%PDF-`. Anything else is `415` rather than a guess that a browser executes.
    """
    try:
        raw = await state.service.document_raw(principal, document_id)
    except UnsupportedFormat as exc:
        raise HTTPException(
            status_code=415,
            detail="the original bytes are not a PDF, PNG or JPEG",
        ) from exc
    return Response(
        content=raw.data,
        media_type=raw.media_type,
        headers={
            "ETag": f'"{raw.content_hash}"',
            "Cache-Control": "private, max-age=31536000, immutable",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
    )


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
        content_hash=view.content_hash,
        media_type=view.media_type,
        title=view.title,
        title_source=view.title_source,
        heading=view.heading,
        origin=view.origin,
        page_count=view.page_count,
        pages=tuple(_page_response(page) for page in view.pages),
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
        bbox=list(block.bbox) if block.bbox is not None else None,
        tables=tuple(_table_response(table) for table in block.tables),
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
                    )
                    for cell in row.cells
                )
            )
            for row in table.rows
        )
    )
