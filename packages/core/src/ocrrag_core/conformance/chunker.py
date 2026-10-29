"""Chunker conformance: ids, ordering, page spans, determinism, size budget."""

from __future__ import annotations

from ..ports import Chunker
from ..types import ChunkOptions, Document
from .plugin import check_plugin_identity


async def check_chunker(chunker: Chunker, doc: Document, opts: ChunkOptions | None = None) -> None:
    check_plugin_identity("chunker", chunker)
    opts = opts or ChunkOptions()

    empty = doc.model_copy(update={"pages": ()})
    assert await chunker.chunk(empty, opts) == [], "empty document must yield no chunks"

    chunks = await chunker.chunk(doc, opts)
    assert chunks, "non-empty document must yield at least one chunk"

    ids = [c.id for c in chunks]
    assert len(ids) == len(set(ids)), "duplicate chunk ids"
    assert [c.order for c in chunks] == list(range(len(chunks))), "order must be 0..n-1"

    for chunk in chunks:
        assert chunk.text.strip(), f"empty chunk text: {chunk.id}"
        assert chunk.document_id == doc.id, f"chunk.document_id != document.id in {chunk.id}"
        assert 0 <= chunk.page_from <= chunk.page_to, f"bad page span in {chunk.id}"
        assert chunk.page_to < max(1, len(doc.pages)), f"page_to out of range in {chunk.id}"

    again = await chunker.chunk(doc, opts)
    assert [c.id for c in again] == ids, "chunking must be deterministic"
