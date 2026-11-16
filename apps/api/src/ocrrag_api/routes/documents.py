"""Document routes: listing, upload, metadata, deletion, chunks and a whole-document re-read."""

from __future__ import annotations

import json
from typing import Annotated, Literal

import anyio
from litestar import delete, get, patch, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.enums import RequestEncodingType
from litestar.params import Body, JSONBody, Parameter
from ocrrag_core import ConfigError, PermanentError, TransientError
from ocrrag_services import (
    DEFAULT_PAGE_SIZE,
    MAX_CORPUS_QUERY_CHARS,
    MAX_DOCUMENT_TITLE_CHARS,
    MAX_FILTER_DOCUMENTS,
    MAX_PAGE_SIZE,
    ORIGIN_TOKENS,
    DeleteReport,
    DocumentInfo,
    Principal,
    ReindexReport,
    parse_attr_pair,
)

from ..batch_schemas import BatchRequest, BatchUploadForm
from ..openapi import DOCUMENT_ERRORS, DOCUMENT_LIST_ERRORS, INGEST_ERRORS, UPLOAD_ERRORS
from ..private_fs import spill_upload
from ..schemas import (
    ChunksResponse,
    DocumentFacets,
    DocumentMetaRequest,
    DocumentsResponse,
    IngestAccepted,
    UploadForm,
)
from .common import DocumentId, Effort


@get("/documents", responses=DOCUMENT_LIST_ERRORS)
async def documents(
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    after: Annotated[str | None, Parameter(max_length=128)] = None,
    q: Annotated[str | None, Parameter(max_length=MAX_CORPUS_QUERY_CHARS)] = None,
    sort: Annotated[
        Literal["id", "title", "pages", "chunks", "added", "relevance"],
        Parameter(description="`added` is newest first; `relevance` ranks matches against `q`."),
    ] = "id",
    # The tokens are listed from `ORIGIN_TOKENS`, so the schema and the server agree by
    # construction; the values themselves are checked in the use case, where the
    # difference between "any of" and "all of" also lives.
    origin: Annotated[
        tuple[str, ...], Parameter(description=f"Any of: {', '.join(ORIGIN_TOKENS)}.")
    ] = (),
    attrs: Annotated[
        tuple[str, ...], Parameter(description="Each `key=value`; all of them must match.")
    ] = (),
    ids: Annotated[
        tuple[str, ...],
        Parameter(description="Exactly these documents, in this order. A list, not a filter."),
    ] = (),
) -> DocumentsResponse:
    """Indexed documents, one page at a time: the values a `document_ids` filter accepts.

    `q` filters by title, file name, source or OCR heading; `sort` orders the filtered set
    before the cursor (`added` is newest first, and a re-read does not move a document).
    `origin` repeats (`?origin=upload&origin=path`, any of) and `attrs` repeats as
    `key=value` (all of: `?attrs=collection%3D2026&attrs=year%3D2026`). All four are
    applied server-side, so a filter over a large corpus does not silently stop at the
    first page the client happened to load, and `total` counts what the filter leaves.

    The origin tokens include `unknown` for documents whose ingest recorded no provenance.
    An unknown token, a malformed `key=value` or a provenance key is a 400: a link that
    names a chip nobody is allowed to see must not quietly answer with the whole corpus.
    """
    if ids:
        # A list that knows its ids asks once. The same route answers both ways because a
        # filter and a paging cursor are the same read; `ids` names the set exactly, and it
        # cannot be combined with a filter or a cursor - the two would contradict.
        if attrs or origin or q or after:
            raise ConfigError("ids cannot be combined with q, origin, attrs or after")
        rows = await state.service.document_rows(principal, ids)
        return DocumentsResponse(
            namespace=state.service.namespace,
            documents=rows,
            total=len(rows),
            total_pages=sum(row.pages for row in rows),
            facets=DocumentFacets(),
        )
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
        total_pages=page.total_pages,
        next_after=page.next_after,
        facets=page.facets,
    )


async def _admit_upload(state: State) -> None:
    """Take one staging slot; past the bound the client retries instead of queueing RAM.

    The semaphore lives on `app.state` so every worker route shares one budget (F-09).
    `acquire_nowait` keeps a refused upload out of the queue entirely: a waiting request
    still holds its parsed body, so waiting would not bound anything.
    """
    try:
        state.upload_semaphore.acquire_nowait()
    except anyio.WouldBlock:
        raise TransientError("server is busy staging uploads; retry later") from None


@post("/documents", status_code=202, responses=UPLOAD_ERRORS)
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
    await _admit_upload(state)
    try:
        # Chunks to a 0600 staging file, aborting past the limit: RAM per request stays
        # flat no matter what the client sends (F-09). The final read is bounded by the
        # same limit the spill enforced.
        spilled = await spill_upload(data.file, root=state.upload_staging)
        try:
            body = await anyio.to_thread.run_sync(spilled.path.read_bytes)
            staged = await state.service.stage_upload(
                principal, name=data.file.filename or "", data=body
            )
        finally:
            spilled.path.unlink(missing_ok=True)
    finally:
        state.upload_semaphore.release()
    job = await state.jobs.submit(
        principal,
        upload_id=staged.upload_id,
        upload_name=staged.name,
        upload_title=data.title,
    )
    return IngestAccepted(job_id=job.id, state=job.state)


@post("/documents/batch", status_code=202, responses=DOCUMENT_ERRORS)
async def batch_documents(
    data: JSONBody[BatchRequest], principal: NamedDependency[Principal], state: State
) -> IngestAccepted:
    """Queue best-effort, non-transactional work; failures are recorded per document.

    Successful items are not rolled back when another fails. The job is durable before 202
    and can be cancelled or retried through the usual jobs API.
    """
    labels: list[str] = []
    for doc_id in data.document_ids:
        try:
            labels.append(await state.service.document_label(principal, doc_id))
        except Exception:
            labels.append(doc_id)
    job = await state.jobs.submit(
        principal,
        batch_action=data.action,
        batch_ids=data.document_ids,
        batch_labels=labels,
        batch_attrs=data.attrs,
    )
    return IngestAccepted(job_id=job.id, state=job.state)


@post("/documents/uploads", status_code=202, responses=UPLOAD_ERRORS)
async def upload_documents(
    data: Annotated[BatchUploadForm, Body(media_type=RequestEncodingType.MULTI_PART)],
    principal: NamedDependency[Principal],
    state: State,
) -> IngestAccepted:
    """Stage a bounded multipart batch before admitting one durable OCR job.

    Each file has the normal per-file limit; the existing aggregate request-body limit also
    applies. The title array is parallel to the file parts, including empty titles.
    """
    principal.require("ingest")
    try:
        try:
            titles = json.loads(data.titles)
        except (TypeError, ValueError) as exc:
            raise PermanentError("titles must be a JSON array of strings") from exc
        if not isinstance(titles, list) or any(not isinstance(title, str) for title in titles):
            raise PermanentError("titles must be a JSON array of strings")
        if not 1 <= len(data.files) <= MAX_FILTER_DOCUMENTS or len(titles) != len(data.files):
            raise PermanentError("files and titles must be equally sized nonempty arrays")
        if any(len(title) > MAX_DOCUMENT_TITLE_CHARS for title in titles):
            raise PermanentError(f"a title must be at most {MAX_DOCUMENT_TITLE_CHARS} characters")
        await _admit_upload(state)
        try:
            items = []
            for file, title in zip(data.files, titles, strict=True):
                spilled = await spill_upload(file, root=state.upload_staging)
                try:
                    body = await anyio.to_thread.run_sync(spilled.path.read_bytes)
                    staged = await state.service.stage_upload(
                        principal, name=file.filename or "", data=body
                    )
                finally:
                    spilled.path.unlink(missing_ok=True)
                items.append((staged.upload_id, staged.name, title))
        finally:
            state.upload_semaphore.release()
        job = await state.jobs.submit(principal, upload_items=items)
        return IngestAccepted(job_id=job.id, state=job.state)
    finally:
        for file in data.files:
            await file.close()


@patch("/documents/{document_id:str}", status_code=200, responses=DOCUMENT_ERRORS)
async def update_document_meta(
    document_id: DocumentId,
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


@delete("/documents/{document_id:str}", status_code=200, responses=DOCUMENT_ERRORS)
async def delete_document(
    document_id: DocumentId,
    principal: NamedDependency[Principal],
    state: State,
) -> DeleteReport:
    """Remove a document from the index and from the reader.

    A hard delete: the API answers 404 when the id is not indexed, so a stale link or a
    typo is visible instead of silently succeeding. Citations in old sessions keep their
    stored snippet (ADR-0033).
    """
    return await state.service.delete_document(principal, document_id)


@post("/documents/{document_id:str}/reindex", status_code=200, responses=DOCUMENT_ERRORS)
async def reindex_document(
    document_id: DocumentId,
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


@get("/documents/{document_id:str}/chunks", responses=DOCUMENT_LIST_ERRORS)
async def document_chunks(
    document_id: DocumentId,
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


@post("/documents/{document_id:str}/reread", status_code=202, responses=INGEST_ERRORS)
async def reread_document(
    document_id: DocumentId,
    principal: NamedDependency[Principal],
    state: State,
    effort: Effort = "auto",
) -> IngestAccepted:
    """Queue a re-read of every page of one document; human pages are left alone.

    `effort=thorough` asks for the engine's best reading of every page it has to read
    (ADR-0094). It is refused (`400`) when `/v1/info` says `ocr_thorough: false`: a job
    that would read as usual under that name is worse than no job.

    The engine may have changed and the index should say what it says now. A document is
    168 OCR calls, so this is a durable job like an upload; the pages a person corrected are
    not re-read, and the job reports how many it kept.
    """
    # Authorize before looking anything up: a 404 for a document the caller may not read is
    # an oracle, and a 403 for a missing one is not.
    principal.require("ingest")
    thorough = effort == "thorough"
    if thorough and not state.service.describe().ocr_thorough:
        raise ConfigError("this pipeline's OCR has no thorough reading to offer")
    label = await state.service.document_label(principal, document_id)
    job = await state.jobs.submit(
        principal, reread_id=document_id, reread_label=label, reread_thorough=thorough
    )
    return IngestAccepted(job_id=job.id, state=job.state)
