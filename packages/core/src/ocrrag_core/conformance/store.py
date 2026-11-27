"""Store conformance: idempotent upsert, ordering, filters, deletion."""

from __future__ import annotations

import math

from ..ports import Store
from ..types import (
    BBox,
    Block,
    Chunk,
    ChunkVec,
    Document,
    DocumentChunks,
    Page,
    StoreFilter,
    TableCell,
    TableData,
    TableRow,
)
from .plugin import check_plugin_identity


def seed_items(doc_id: str, n: int, dim: int, offset: float = 0.0) -> list[ChunkVec]:
    result: list[ChunkVec] = []
    for i in range(n):
        vec = [0.0] * dim
        vec[i % dim] = 1.0
        vec[(i + 1) % dim] = 0.5
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        chunk = Chunk(
            id=f"{doc_id}:{i}",
            document_id=doc_id,
            text=f"chunk {i} of {doc_id}",
            order=i,
            page_from=0,
            page_to=0,
        )
        result.append(ChunkVec(chunk=chunk, embedding=tuple(v / norm + offset for v in vec)))
    return result


def _paged_items(doc_id: str, spans: tuple[tuple[int, int], ...], dim: int) -> list[ChunkVec]:
    """Chunks with explicit page spans: a window read must honour overlap, not equality."""
    items: list[ChunkVec] = []
    for order, (page_from, page_to) in enumerate(spans):
        vec = [1.0] + [0.0] * (dim - 1)
        chunk = Chunk(
            id=f"{doc_id}:{order}",
            document_id=doc_id,
            text=f"page {page_from}-{page_to} of {doc_id}",
            order=order,
            page_from=page_from,
            page_to=page_to,
        )
        items.append(ChunkVec(chunk=chunk, embedding=tuple(vec)))
    return items


def seed_document(document_id: str) -> Document:
    """A document with everything a canonical store must round-trip.

    Two pages, a typed heading, a table with a header row and a `rowspan`, geometry and a
    float confidence: the parts that a chunks-only store loses and a naive JSON column
    silently mangles (ADR-0031).
    """
    table = TableData(
        rows=(
            TableRow(
                cells=(
                    TableCell(text="услуга", header=True),
                    TableCell(text="цена", header=True),
                )
            ),
            TableRow(
                cells=(
                    TableCell(text="поставка", rowspan=2),
                    TableCell(text="100"),
                )
            ),
            TableRow(cells=(TableCell(text="200"),)),
        )
    )
    return Document(
        id=document_id,
        source="subset30/scan%20final.pdf",
        content_hash="a" * 64,
        source_name="scan final.pdf",
        media_type="application/pdf",
        title="Акт приёма-передачи",
        title_source="ocr",
        heading="Акт приёма-передачи",
        origin="connector",
        pages=(
            Page(
                index=0,
                width=2480,
                height=3508,
                # The engine's own reading order: a store that drops it hands the page to
                # a geometry sort and silently undoes the edit (ADR-0044, store@8).
                ordered=True,
                blocks=(
                    Block(
                        id=f"{document_id}-p0-b0",
                        type="title",
                        text="Акт приёма-передачи",
                        bbox=BBox(x0=10.0, y0=20.5, x1=300.0, y1=60.0),
                        confidence=0.97,
                    ),
                    Block(
                        id=f"{document_id}-p0-b1",
                        type="table",
                        text="<table><tr><td>supply</td></tr></table>",
                        bbox=BBox(x0=10.0, y0=70.0, x1=300.0, y1=200.0),
                        tables=(table,),
                    ),
                ),
            ),
            Page(
                index=1,
                width=2480,
                height=3508,
                blocks=(
                    Block(
                        id=f"{document_id}-p1-b0",
                        type="text",
                        text="Подписи сторон",
                    ),
                ),
            ),
        ),
        attrs={"ocr": "conformance"},
    )


async def check_store(store: Store, ns: str = "conformance") -> None:
    check_plugin_identity("store", store)
    assert isinstance(store.dim, int), "dim must be an int"
    assert store.dim > 0, "dim must be positive"

    assert await store.count(ns) == 0, f"namespace {ns!r} must start empty"
    assert await store.document_stats(ns) == (), "empty namespace must have no documents"

    items = seed_items("doc-a", 3, store.dim)
    await store.upsert(ns, items)
    assert await store.count(ns) == 3, "upsert lost items"
    stats = await store.document_stats(ns)
    assert len(stats) == 1, "document_stats must group chunks by document"
    assert stats[0].document_id == "doc-a"
    assert stats[0].chunks == 3, "document_stats must count stored chunks"
    assert (stats[0].page_from, stats[0].page_to) == (0, 0), "document_stats lost the page range"
    # --- arrival (store@10, ADR-0095): set once, kept by every later write ----
    arrived = stats[0].added_at
    assert arrived is not None, "document_stats must say when the document arrived"
    assert arrived.utcoffset() is not None, "added_at must be timezone-aware"

    await store.upsert(ns, items)
    assert await store.count(ns) == 3, "upsert must be idempotent per chunk id"
    assert (await store.document_stats(ns))[0].added_at == arrived, (
        "a repeated upsert must not move the arrival"
    )

    probe = items[0].embedding
    hits = await store.query(ns, probe, 2)
    assert len(hits) <= 2, "query ignored k"
    assert hits, "query returned nothing for indexed vector"
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True), "hits must be ordered by score desc"
    assert hits[0].chunk.id == items[0].chunk.id, "exact vector must rank its own chunk first"
    assert all(math.isfinite(h.score) for h in hits), "non-finite score"
    assert all(h.score_kind == "cosine" for h in hits), "store must report score_kind=cosine"

    assert await store.query(ns, probe, 0) == [], "k=0 must return no hits"

    other = seed_items("doc-b", 2, store.dim)
    await store.upsert(ns, other)
    listed = await store.document_stats(ns)
    assert [stat.document_id for stat in listed] == ["doc-a", "doc-b"], (
        "document_stats must list every document once, ordered by id"
    )
    assert [stat.chunks for stat in listed] == [3, 2], "document_stats counted wrong chunks"
    assert listed[0].added_at == arrived, "a new document must not move another one's arrival"
    later = listed[1].added_at
    assert later is not None, "every listed document must carry its arrival"
    assert later >= arrived, "a document written later cannot have arrived earlier"

    await store.replace_document(
        ns, "doc-src", seed_items("doc-src", 2, store.dim), source="act.txt"
    )
    sourced = next(item for item in await store.document_stats(ns) if item.document_id == "doc-src")
    assert sourced.source == "act.txt", "document_stats lost the source given to replace_document"
    assert (await store.document_stat(ns, "doc-src")) == sourced, (
        "document_stat must agree with document_stats"
    )
    assert await store.document_stat(ns, "missing-id") is None, "unknown id must yield None"
    by_source = await store.documents_by_source(ns, "act.txt")
    assert [s.document_id for s in by_source] == ["doc-src"], (
        "documents_by_source missed the document"
    )
    assert await store.documents_by_source(ns, "no-such-source") == (), (
        "unknown source must yield empty"
    )
    read = await store.chunks(ns, "doc-src")
    assert read == DocumentChunks(
        document_id="doc-src",
        source="act.txt",
        chunks=tuple(item.chunk for item in seed_items("doc-src", 2, store.dim)),
    ), "chunks must return the stored chunks in order, with the source"
    assert await store.chunks(ns, "missing") == DocumentChunks(document_id="missing"), (
        "an unknown document must yield an empty window, not an error"
    )
    await store.delete_document(ns, "doc-src")

    await store.replace_document(
        ns, "doc-p", _paged_items("doc-p", ((0, 1), (2, 4), (5, 5)), store.dim), source="scan.pdf"
    )
    window = await store.chunks(ns, "doc-p", page_from=3, page_to=3)
    assert [chunk.id for chunk in window.chunks] == ["doc-p:1"], (
        "a page window must select chunks whose span overlaps it"
    )
    assert window.source == "scan.pdf", "a window lost the document source"
    await store.delete_document(ns, "doc-p")
    assert await store.chunks(ns, "doc-p") == DocumentChunks(document_id="doc-p"), (
        "delete_document must remove the stored source together with the chunks"
    )
    filtered = await store.query(ns, probe, 10, StoreFilter(document_ids=("doc-b",)))
    assert filtered, "document_ids filter returned nothing"
    assert {h.chunk.document_id for h in filtered} == {"doc-b"}, "filter leaked other documents"

    replaced = seed_items("doc-a", 2, store.dim)
    await store.replace_document(ns, "doc-a", replaced)
    assert await store.count(ns) == 4, "replace_document must swap chunks, not append"
    swapped_stat = (await store.document_stats(ns))[0]
    assert swapped_stat.chunks == 2, "document_stats kept stale chunks"
    assert swapped_stat.added_at == arrived, (
        "replace_document swaps the chunks of the same document: the arrival must survive it"
    )
    swapped = await store.query(ns, replaced[0].embedding, 10, StoreFilter(document_ids=("doc-a",)))
    assert len(swapped) == 2, "replace_document left stale chunks behind"
    await store.replace_document(ns, "doc-a", [])
    assert await store.count(ns) == 2, "replace_document with empty items must delete the document"
    await store.upsert(ns, items)

    removed = await store.delete_document(ns, "doc-a")
    assert removed == 3, f"delete_document returned {removed}, expected 3"
    assert await store.count(ns) == 2, "delete_document removed wrong amount"
    assert [stat.document_id for stat in await store.document_stats(ns)] == ["doc-b"], (
        "document_stats still lists a deleted document"
    )
    assert await store.delete_document(ns, "doc-a") == 0, "repeated delete must be a no-op"

    # --- canonical document (store@4, title since store@5) ------------------
    doc = seed_document("doc-canon")
    # Chunker-owned attrs must survive a later rename or tag: the store merges into
    # chunk attrs, it does not replace them (store@7).
    canon_items = [
        item.model_copy(
            update={"chunk": item.chunk.model_copy(update={"attrs": {"split": "layout"}})}
        )
        for item in seed_items(doc.id, 2, store.dim)
    ]
    await store.replace_document(
        ns,
        doc.id,
        canon_items,
        source=doc.source,
        document=doc,
    )
    stored = await store.document(ns, doc.id)
    assert stored == doc, "document() must round-trip pages, typed blocks and tables exactly"
    windowed = await store.document(ns, doc.id, page_from=1, page_to=1)
    assert windowed is not None, "document() lost a document when asked for a page window"
    assert [page.index for page in windowed.pages] == [1], "document() ignored the page window"
    assert windowed.title == doc.title, "document() dropped the title when reading a window"
    assert windowed.source == doc.source, "document() dropped the source when reading a window"
    canon = next(item for item in await store.document_stats(ns) if item.document_id == doc.id)
    assert canon.source == doc.source, "document_stats lost the source of a canonical document"
    assert canon.source_name == doc.source_name, "document_stats lost source_name"
    assert canon.content_hash == doc.content_hash, "document_stats lost content_hash"
    assert canon.title == doc.title, "document_stats lost the document title"
    assert canon.title_source == doc.title_source, "document_stats lost the title provenance"
    assert canon.heading == doc.heading, "document_stats lost the OCR heading"
    assert canon.origin == doc.origin, "document_stats lost the document origin"
    assert canon.attrs == doc.attrs, "document_stats lost the document attrs"
    assert canon.page_from == 0, "document_stats lost the first page"
    assert canon.page_to == 1, "document_stats lost the last page"
    assert canon.page_count == 2, "document_stats lost the canonical page count"
    assert canon.added_at is not None, "a canonical document must carry its arrival"

    # `document_by_hash` is what makes an upload idempotent: the bytes are the identity,
    # so the same hash must find the same document, and an unknown or empty hash must not
    # match anything (store@6, ADR-0033).
    by_hash = await store.document_by_hash(ns, doc.content_hash)
    assert by_hash is not None, "document_by_hash did not find the document with these bytes"
    assert by_hash.document_id == doc.id, "document_by_hash returned another document"
    assert by_hash.chunks == canon.chunks, "document_by_hash lost the chunk count"
    assert by_hash.added_at == canon.added_at, "document_by_hash lost the arrival"
    assert await store.document_by_hash(ns, "b" * 64) is None, (
        "document_by_hash matched an unknown hash"
    )
    assert await store.document_by_hash(ns, "") is None, "an empty hash must never match"

    # --- document metadata (store@7): rename and tag without a re-ingest ------
    renamed = await store.update_document_meta(ns, doc.id, title="Акт за октябрь")
    assert renamed is not None, "update_document_meta lost a known document"
    assert renamed.title == "Акт за октябрь", "update_document_meta did not rename"
    assert renamed.title_source == "uploader", "a typed name is marked as uploaded"
    assert renamed.heading == doc.heading, "a rename must keep the OCR heading"
    assert renamed.attrs == doc.attrs, "a rename must not touch the tags"
    assert renamed.added_at == canon.added_at, "a rename must not move the arrival"
    after_rename = await store.document(ns, doc.id)
    assert after_rename is not None, "a renamed document stopped being canonical"
    assert (after_rename.title, after_rename.title_source) == ("Акт за октябрь", "uploader"), (
        "document() and document_stats() disagree about the name"
    )

    tagged = await store.update_document_meta(ns, doc.id, attrs={"collection": "2026"})
    assert tagged is not None, "update_document_meta lost a known document"
    assert tagged.attrs == {**doc.attrs, "collection": "2026"}, (
        "update_document_meta must merge tags instead of replacing them"
    )
    assert tagged.title == "Акт за октябрь", "tagging must not touch the name"
    assert tagged.added_at == canon.added_at, "a tag must not move the arrival"
    found = await store.query(ns, probe, 10, StoreFilter(attrs={"collection": "2026"}))
    assert {hit.chunk.document_id for hit in found} == {doc.id}, (
        "a tag must reach the chunks, because StoreFilter(attrs=...) filters chunks"
    )
    tagged_chunks = await store.chunks(ns, doc.id)
    assert all(chunk.attrs.get("collection") == "2026" for chunk in tagged_chunks.chunks), (
        "the tag did not reach every chunk"
    )
    assert all(chunk.attrs.get("split") == "layout" for chunk in tagged_chunks.chunks), (
        "a tag must merge into chunk attrs, not replace the chunker's own keys"
    )
    # ADR-0075: the owner is data like any other tag — it round-trips through
    # metadata and chunk rows, and `StoreFilter(attrs=...)` selects it. Stores with
    # a second layer (pgvector RLS) fence it further; conformance pins the data.
    owned = await store.update_document_meta(ns, doc.id, attrs={"owner": "u1"})
    assert owned is not None, "update_document_meta lost a known document"
    assert owned.attrs.get("owner") == "u1", "update_document_meta lost the owner tag"
    owned_hits = await store.query(ns, probe, 10, StoreFilter(attrs={"owner": "u1"}))
    assert {hit.chunk.document_id for hit in owned_hits} == {doc.id}, (
        "an owner tag must filter chunks like any other tag"
    )
    # ADR-0075, F-20: the public mark reads as everyone's. A filter for another
    # owner still matches it — the fence is `owner IN (subject, '*')`, not an
    # exact match. Both implementations (FakeStore, pgvector `where`) pin this.
    public = await store.update_document_meta(ns, doc.id, attrs={"owner": "*"})
    assert public is not None, "update_document_meta lost a known document"
    for watcher in ("u1", "u2"):
        seen = await store.query(ns, probe, 10, StoreFilter(attrs={"owner": watcher}))
        assert {hit.chunk.document_id for hit in seen} == {doc.id}, (
            f"a public document must match an owner filter for {watcher!r}"
        )

    cleared = await store.update_document_meta(ns, doc.id, attrs={"collection": ""})
    assert cleared is not None, "update_document_meta lost a known document"
    assert "collection" not in cleared.attrs, "an empty value must delete the tag"
    assert await store.query(ns, probe, 10, StoreFilter(attrs={"collection": "2026"})) == [], (
        "a deleted tag must stop filtering chunks"
    )
    assert all(
        "collection" not in chunk.attrs for chunk in (await store.chunks(ns, doc.id)).chunks
    ), "a deleted tag must leave the chunks too"

    assert await store.update_document_meta(ns, "missing", title="Нет") is None, (
        "an unknown document must be None, not an error"
    )
    assert await store.update_document_meta(ns, "doc-a", title="Чанки без документа") is None, (
        "a chunk-only document has no metadata to change"
    )

    # Replacing chunks without a document must drop the stale canonical text: a page that
    # survives a re-chunk with different content is worse than no page at all.
    await store.replace_document(ns, doc.id, seed_items(doc.id, 1, store.dim))
    assert await store.document(ns, doc.id) is None, (
        "a chunk-only replace must not keep a stale canonical document"
    )
    rechunked = await store.document_stat(ns, doc.id)
    assert rechunked is not None, "a chunk-only replace lost the document"
    assert rechunked.added_at == canon.added_at, (
        "dropping the canonical text is still the same document: the arrival must survive"
    )

    await store.replace_document(
        ns, doc.id, seed_items(doc.id, 1, store.dim), source=doc.source, document=doc
    )
    reread = await store.document_stat(ns, doc.id)
    assert reread is not None, "a re-read lost the document"
    assert reread.added_at == canon.added_at, (
        "a re-read writes the canonical document again: the arrival must survive it"
    )
    await store.delete_document(ns, doc.id)
    assert await store.document(ns, doc.id) is None, (
        "delete_document must remove the canonical document with the chunks"
    )
    assert await store.document_by_hash(ns, doc.content_hash) is None, (
        "delete_document must remove the hash binding"
    )
    assert await store.document(ns, "missing") is None, (
        "an unknown document must be None, not an error"
    )
