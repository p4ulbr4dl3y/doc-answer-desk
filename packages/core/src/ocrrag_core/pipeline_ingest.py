"""Ingestion use cases: OCR, corrections, chunking, embedding and atomic replacement.

Every write shares the same tail (`_index`); a fresh ingest, a reindex after a correction
and a single-page re-read differ only in what they read and what the store keeps.
"""

# These modules are one implementation of `Pipeline`: private members are package-internal.
# pyright: reportPrivateUsage=false, reportUnusedFunction=false

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING

import anyio

from .attrs import merge_user_attrs, reread_page_attrs, user_attrs
from .blocks import refine_types
from .corrections import (
    PageVersion,
    apply_page_versions,
    corrected_pages,
    keep_corrected_pages,
    stale_pages,
)
from .errors import ConfigError, ContextFailed, EmbedFailed, OcrFailed
from .ocr_quality import require_indexable_ocr
from .pipeline_catalog import _sha256
from .pipeline_catalog import source_name as _name_from_uri
from .ports import Contextualizer, OcrEngine
from .titles import resolve_title
from .types import (
    BBox,
    Block,
    Chunk,
    ChunkVec,
    Document,
    IngestEvent,
    IngestNotice,
    IngestNoticeKind,
    IngestResult,
    IngestStage,
    OcrEffort,
    Page,
    RawDoc,
    SourceKind,
    SourceRef,
)

if TYPE_CHECKING:
    from .pipeline import Pipeline


async def ingest(pipeline: Pipeline, source: SourceRef | RawDoc) -> Document:
    return (await pipeline.ingest_document(source)).document


async def ingest_document(
    pipeline: Pipeline,
    source: SourceRef | RawDoc,
    *,
    title: str = "",
    attrs: Mapping[str, str] | None = None,
    source_name: str = "",
    origin: SourceKind = "",
    progress: Callable[[IngestEvent], None] | None = None,
    versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
    keep_corrected: Document | None = None,
) -> IngestResult:
    """Fetch (if needed), OCR, chunk, embed, atomically index. Idempotent per doc id.

    `title` is a name supplied by the uploader. An explicit name wins over the OCR
    heading, but the heading is still stored, and a value that is not a title is
    ignored rather than repaired (ADR-0033). `source_name` is the original file name
    an adapter already knows (an upload has no path to derive it from). `origin`
    records how the document entered the index so a connector scan can tell an upload
    from a deleted file.

    `attrs` is the previous reading's metadata when this call is a re-read or a repeat
    ingest. Its user tags are merged into the new document, while the engine's own
    provenance (`ocr`, `dpi`, …) comes from the fresh reading: a tag is data a person
    set, not something OCR is allowed to replace (ADR-0036).

    `progress` hears the stage about to run (`ocr`, `chunking`, `contextualizer`,
    `embedding`, `indexing`); a stage that is not configured is never announced. The
    callback is synchronous and runs before the work, so a long OCR is reported as
    "ocr" rather than as a stalled counter. It is a method parameter, not a port:
    the contract of the plugins does not change.

    `versions_for` answers "which pages of this document did a human correct?"
    (ADR-0044). It is called with the id the document turns out to have, which is not
    known before OCR or a connector fetch, and the answers replace what OCR read before
    the chunker sees it. The skipped pages are announced on the `ocr` step rather than
    swallowed: a re-recognition that overwrote a person's work silently is worse than
    one that refused. Applying them here, on the same path as a fresh ingest, is what
    keeps "corrected" from meaning "corrected until the next scan".

    `keep_corrected` is the store's current reading, and passing it turns this call into
    a re-read: the engine still reads every page, but a page a person corrected keeps the
    machine page it already had (ADR-0044, clause 18). That is the only way to honour
    "a re-read must not touch a human's page" when the engine answers for the whole
    document, and it is also what keeps those corrections applicable — their fingerprint
    was written over exactly that page.
    """

    def report(stage: str) -> None:
        if progress is not None:
            progress(IngestEvent(stage=IngestStage(stage)))

    with pipeline._tracer.span("pipeline.ingest", {"namespace": pipeline.namespace}):
        if isinstance(source, RawDoc):
            raw = source
        else:
            connector = pipeline._need("connector")
            raw = await pipeline._stage("connector", "fetch", lambda: connector.fetch(source))

        if not raw.content_hash:
            raw = raw.model_copy(update={"content_hash": _sha256(raw.data)})

        ocr = pipeline._need("ocr")
        _check_effort(ocr, raw.effort)
        report("ocr")
        doc = await pipeline._stage("ocr", "to_document", lambda: ocr.to_document(raw))
        require_indexable_ocr(doc)
        if not doc.id:
            doc = doc.model_copy(update={"id": raw.content_hash[:16]})
        # Canonical metadata belongs to the document, not to the chunk rows: the hash
        # proves which bytes produced this text, the name is what a human reads, and
        # the media type is how a client knows it is looking at a scan (ADR-0031).
        updates: dict[str, str] = {}
        if not doc.content_hash:
            updates["content_hash"] = raw.content_hash
        if not doc.source_name:
            updates["source_name"] = source_name or _name_from_uri(doc.source or raw.uri)
        if not doc.media_type:
            updates["media_type"] = raw.media_type
        if origin:
            updates["origin"] = origin
        if updates:
            doc = doc.model_copy(update=updates)
        if attrs:
            # A repeat ingest replaces the engine's provenance, never a person's tags.
            doc = doc.model_copy(update={"attrs": merge_user_attrs(doc.attrs, attrs)})
        doc = refine_types(doc)
        versions = (
            ()
            if versions_for is None
            else tuple(await anyio.to_thread.run_sync(versions_for, doc.id))
        )
        kept: tuple[int, ...] = ()
        if versions and keep_corrected is not None:
            doc, kept = keep_corrected_pages(doc, keep_corrected, versions)
            if kept:
                # A page a person corrected and a re-read kept: the adapter words it.
                _notice(progress, IngestNoticeKind.KEPT_CORRECTED, len(kept))
        if versions:
            taken = corrected_pages(versions) & {page.index for page in doc.pages}
            skipped = sorted(taken - set(kept))
            if skipped:
                _notice(progress, IngestNoticeKind.APPLIED_CORRECTIONS, len(skipped))
            # A page that has been re-recognised into something else is not the page a
            # person corrected: say how many corrections were left out instead of
            # pasting them over text they were never written for.
            stale = stale_pages(doc, versions)
            if stale:
                _notice(progress, IngestNoticeKind.STALE_CORRECTIONS, len(stale))
        # `machine` is what OCR read, `doc` is what a reader should see. The store keeps
        # the machine's reading and the correction lives beside it as a version: writing
        # the human pages into the store would make them the document's own text, and
        # restoring the machine reading would then have nothing to return to.
        machine = doc
        doc = apply_page_versions(doc, versions) if versions else doc
        doc, machine = _retitled(doc, machine, title)

        chunks = await pipeline._index(doc, report, persist=machine)
        return IngestResult(
            document=doc,
            chunks=tuple(chunks),
            namespace=pipeline.namespace,
            kept_pages=kept,
        )


def _retitled(doc: Document, machine: Document, supplied: str = "") -> tuple[Document, Document]:
    """Give a write path the title its pages now say, keeping an uploader's name.

    A re-index or a re-read can change the `title` block, and the document's name must
    follow it unless a person typed one. Both the reader's copy and the machine copy are
    updated together: the store keeps the machine reading, and a title that lived only in
    the corrected copy would disappear on the next undo.
    """
    chosen, title_source, heading = resolve_title(doc.pages, supplied)
    if not chosen and doc.title:
        # An engine may name the document directly instead of emitting a `title` block:
        # that name is still OCR provenance, and it is also its heading.
        chosen, title_source = doc.title, "ocr"
        heading = heading or doc.heading or doc.title
    if not chosen:
        return doc, machine
    update = {
        "title": chosen,
        "title_source": title_source,
        "heading": heading or doc.heading,
    }
    return doc.model_copy(update=update), machine.model_copy(update=update)


async def _index(
    pipeline: Pipeline,
    doc: Document,
    report: Callable[[str], None],
    *,
    persist: Document | None = None,
) -> list[Chunk]:
    """Chunk, embed and replace one document's chunks: the tail every write shares.

    `doc` is read; `persist` is remembered. They differ exactly when a person corrected a
    page: the chunks are built from the corrected text, and the document the store keeps
    is the machine's reading, because a correction must stay reversible.
    """
    document = doc if persist is None else persist
    require_indexable_ocr(doc)
    require_indexable_ocr(document)
    opts = pipeline.spec.options
    chunker = pipeline._need("chunker")
    report("chunking")
    chunks = await pipeline._stage("chunker", "chunk", lambda: chunker.chunk(doc, opts.chunk))

    contextualizer = pipeline._parts.get("contextualizer")
    if contextualizer is not None:
        if not isinstance(contextualizer, Contextualizer):
            raise ConfigError("contextualizer stage does not implement Contextualizer")
        report("contextualizer")
        enriched = await pipeline._stage(
            "contextualizer",
            "contextualize",
            lambda: contextualizer.contextualize(doc, chunks),
        )
        _require_same_chunks(chunks, enriched)
        chunks = enriched

    # A tag a person set is a filter, and `StoreFilter(attrs=...)` reads chunk rows: it
    # must reach every chunk on every write path, not only the one `update_document_meta`
    # performed. Engine provenance stays on the document and is not copied here.
    tags = user_attrs(document.attrs)
    if tags:
        chunks = [chunk.model_copy(update={"attrs": {**chunk.attrs, **tags}}) for chunk in chunks]

    embedder = pipeline._need("embedder")
    report("embedding")
    vectors = await pipeline._stage(
        "embedder",
        "embed",
        lambda: embedder.embed([c.text for c in chunks], opts.embed, kind="document"),
    )
    if len(vectors) != len(chunks):
        raise EmbedFailed(f"embedder returned {len(vectors)} vectors for {len(chunks)} chunks")

    items = [
        ChunkVec(chunk=chunk, embedding=vec) for chunk, vec in zip(chunks, vectors, strict=True)
    ]
    store = pipeline._need("store")
    report("indexing")
    await pipeline._stage(
        "store",
        "replace_document",
        lambda: store.replace_document(
            pipeline.namespace, doc.id, items, source=doc.source, document=document
        ),
    )
    return chunks


async def reindex_document(
    pipeline: Pipeline,
    document_id: str,
    *,
    versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
    progress: Callable[[IngestEvent], None] | None = None,
) -> int:
    """Rebuild one stored document's chunks without re-reading its bytes.

    A correction edits the page, and the page is already the document the store holds;
    what lags behind is the chunk rows. Re-running OCR to fix a line would be absurd —
    and for an upload impossible, because the same file hashes to a document that is
    already indexed and the upload short-circuits. So the page is chunked again from
    what the store has, with the human pages replaced by `versions_for` the same way an
    ingest does it, and the chunks are replaced atomically.

    Returns the number of chunks written. A document that is not in the store is
    `ConfigError`: there is nothing to rebuild from.
    """

    def report(stage: str) -> None:
        if progress is not None:
            progress(IngestEvent(stage=IngestStage(stage)))

    document = await pipeline.document(document_id)
    if document is None:
        raise ConfigError(f"document {document_id!r} is not in the store")
    versions = (
        ()
        if versions_for is None
        else tuple(await anyio.to_thread.run_sync(versions_for, document.id))
    )
    corrected = apply_page_versions(document, versions) if versions else document
    # A corrected `title` block must rename the document; an uploader's name stays.
    corrected, stored = _retitled(
        corrected,
        document,
        document.title if document.title_source == "uploader" else "",
    )
    with pipeline._tracer.span("pipeline.reindex", {"namespace": pipeline.namespace}):
        # `stored` is what the store keeps — the machine's reading — and `corrected` is
        # what the chunks are built from. Writing the human page back into the document
        # would make the correction irreversible, which is the one thing it must not be.
        chunks = await pipeline._index(corrected, report, persist=stored)
    return len(chunks)


async def reread_page(
    pipeline: Pipeline,
    document_id: str,
    index: int,
    image: bytes,
    *,
    uri: str = "",
    versions_for: Callable[[str], Sequence[PageVersion]] | None = None,
    progress: Callable[[IngestEvent], None] | None = None,
    effort: OcrEffort = "auto",
) -> IngestResult:
    """Read one page again and replace only that page's machine reading (ADR-0044).

    `effort="thorough"` is how a person overrules the engine's own choice for this page
    (ADR-0094). Either way the page's provenance in the document's attrs is replaced by
    the new reading's: the store must not go on describing a reading it no longer holds.

    The reason to do this at all is that a whole document is a bad unit for a repair: a
    page the engine mangled into one block is fixed by reading that page, not by paying
    for 167 more OCR calls. The crop-free raster comes from the caller, because rendering
    is the service's job and the pipeline already knows how to read one image.

    Geometry stays: a page's width and height are the page's, and a block read from a
    raster rendered at another size would carry boxes in the wrong frame. Only the
    blocks and the order are the machine's to replace.

    Human pages are re-applied through `versions_for` exactly as on any write path, so a
    correction elsewhere in the document survives this. The page being re-read is usually
    the one with no version — the service refuses a page a person corrected, because
    replacing the machine page under a version would invalidate it.
    """

    def report(stage: str) -> None:
        if progress is not None:
            progress(IngestEvent(stage=IngestStage(stage)))

    previous = await pipeline.document(document_id)
    if previous is None:
        raise ConfigError(f"document {document_id!r} is not in the store")
    pages = {page.index: page for page in previous.pages}
    if index not in pages:
        raise ConfigError(f"document {document_id!r} has no page {index}")
    read = await _read_raster(pipeline, image, uri or f"{document_id}:p{index}", effort)
    reading = read.pages[0]
    replaced = pages[index].model_copy(
        update={"blocks": _in_page_units(reading, pages[index]), "ordered": reading.ordered}
    )
    machine = previous.model_copy(
        update={
            "pages": tuple(replaced if page.index == index else page for page in previous.pages),
            "attrs": reread_page_attrs(previous.attrs, read.attrs, index, len(previous.pages)),
        }
    )
    versions = (
        ()
        if versions_for is None
        else tuple(await anyio.to_thread.run_sync(versions_for, previous.id))
    )
    doc = apply_page_versions(machine, versions) if versions else machine
    doc, machine = _retitled(
        doc, machine, previous.title if previous.title_source == "uploader" else ""
    )
    with pipeline._tracer.span("pipeline.reread_page", {"namespace": pipeline.namespace}):
        # `machine` is the new reading and what the store keeps; `doc` is what a reader
        # sees. Writing the corrected page into the store would make the correction the
        # document's own text, and restoring the machine reading would have nothing to
        # return to — the same rule every other write on this path obeys.
        chunks = await pipeline._index(doc, report, persist=machine)
    return IngestResult(document=doc, chunks=tuple(chunks), namespace=pipeline.namespace)


async def recognize_page(pipeline: Pipeline, image: bytes, *, uri: str = "region.png") -> Page:
    """Run one raster through the OCR stage and return the page it read.

    A rectangle of a page is a page with a different frame: the engine is asked about the
    crop and knows nothing about where it came from, so the caller puts the blocks back.
    This is why region OCR needs no new port method — a crop is a document whose page
    happens to be small.
    """
    return (await _read_raster(pipeline, image, uri, "auto")).pages[0]


async def _read_raster(pipeline: Pipeline, image: bytes, uri: str, effort: OcrEffort) -> Document:
    """One image through the OCR stage, as the one-page document the engine answered with."""
    ocr = pipeline._need("ocr")
    _check_effort(ocr, effort)
    raw = RawDoc(uri=uri, data=image, media_type="image/png", effort=effort)
    doc = await pipeline._stage("ocr", "to_document", lambda: ocr.to_document(raw))
    require_indexable_ocr(doc)
    doc = refine_types(doc)
    if not doc.pages:
        raise OcrFailed("OCR returned no pages for the region")
    return doc


def _check_effort(ocr: OcrEngine, effort: OcrEffort) -> None:
    """Refuse an effort the engine never declared: ignoring it would look like obeying it."""
    if effort != "auto" and not ocr.capabilities.thorough:
        raise ConfigError(f"ocr:{ocr.name} has no {effort} reading to offer")


def _in_page_units(reading: Page, page: Page) -> tuple[Block, ...]:
    """Move a reading's boxes from the raster's frame into the page's own units.

    The engine answers in the frame of the image it was given: a page rendered at 200 dpi
    comes back with boxes in pixels, while the store keeps this page in its own units
    (`Page.width` x `Page.height`). Copying the boxes across unscaled is invisible until the
    chunker, which orders blocks by geometry, reads the page in a different order.

    The reading's own size is the frame — never a constant the caller assumed, because a
    large page is downscaled before it is sent. A reading that does not report one is taken
    at face value, which is what the conformance suite requires of every engine.
    """
    if reading.width <= 0 or reading.height <= 0 or page.width <= 0 or page.height <= 0:
        return reading.blocks
    sx = page.width / reading.width
    sy = page.height / reading.height
    if sx == 1.0 and sy == 1.0:
        return reading.blocks
    return tuple(
        block
        if block.bbox is None
        else block.model_copy(
            update={
                "bbox": BBox(
                    x0=block.bbox.x0 * sx,
                    y0=block.bbox.y0 * sy,
                    x1=block.bbox.x1 * sx,
                    y1=block.bbox.y1 * sy,
                )
            }
        )
        for block in reading.blocks
    )


def _notice(
    progress: Callable[[IngestEvent], None] | None,
    kind: IngestNoticeKind,
    count: int,
) -> None:
    """A correction event on the OCR step; only the adapter decides what it says."""
    if progress is not None:
        progress(
            IngestEvent(
                stage=IngestStage.OCR,
                notice=IngestNotice(kind=kind, count=count),
            )
        )


def _require_same_chunks(before: Sequence[Chunk], after: Sequence[Chunk]) -> None:
    """A contextualizer may only prepend text: identity, order and provenance belong elsewhere.

    The same rules are checked by `check_contextualizer`, but conformance runs in tests, not
    in production, and a plugin that silently drops a chunk would leave the index smaller than
    the document. So the pipeline guards the contract on every ingest, before any embedding.
    """
    if len(before) != len(after):
        raise ContextFailed(f"contextualizer returned {len(after)} chunks for {len(before)}")
    for old, new in zip(before, after, strict=True):
        if (old.id, old.order) != (new.id, new.order):
            raise ContextFailed(
                f"contextualizer changed chunk identity: "
                f"{old.id}#{old.order} -> {new.id}#{new.order}"
            )
        if old.document_id != new.document_id:
            raise ContextFailed(f"contextualizer changed document_id in {old.id}")
        if (old.page_from, old.page_to) != (new.page_from, new.page_to):
            raise ContextFailed(f"contextualizer changed the page span in {old.id}")
        if not new.text.endswith(old.text):
            raise ContextFailed(
                f"contextualizer must only prepend to text, it rewrote the chunk: {old.id}"
            )
        if len(new.text) <= len(old.text):
            raise ContextFailed(f"contextualizer returned the chunk unchanged: {old.id}")
