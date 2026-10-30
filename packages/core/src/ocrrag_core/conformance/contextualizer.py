"""Contextualizer conformance: identity, order, prefix-only growth, determinism."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from ..ports import Contextualizer
from ..types import Chunk, Document
from .plugin import check_plugin_identity


async def check_contextualizer(
    contextualizer: Contextualizer,
    doc: Document,
    *,
    fresh: Callable[[], Awaitable[Contextualizer]] | None = None,
) -> None:
    """`fresh` builds a configured instance of the same plugin.

    With it the suite also proves that the prefixes are reproducible: a second instance must
    return the same text. A plugin backed by a chat model can only promise that by caching
    generated context by content, so passing `fresh` is the honest way to test the promise.
    """
    check_plugin_identity("contextualizer", contextualizer)

    empty = await contextualizer.contextualize(doc, [])
    assert empty == [], "no chunks in, no chunks out"

    source = _chunks(doc)
    out = await contextualizer.contextualize(doc, source)
    assert len(out) == len(source), "contextualizer must not add or drop chunks"
    assert [c.id for c in out] == [c.id for c in source], "chunk ids and order must survive"

    for before, after in zip(source, out, strict=True):
        assert after.document_id == before.document_id, f"document_id changed in {before.id}"
        assert (after.order, after.page_from, after.page_to) == (
            before.order,
            before.page_from,
            before.page_to,
        ), f"order or page span changed in {before.id}"
        assert after.text.endswith(before.text), f"text must only grow by a prefix: {before.id}"
        assert len(after.text) > len(before.text), (
            f"contextualizer returned the chunk unchanged: {before.id}; "
            "a stage that adds nothing does not belong in the pipeline"
        )

    again = await contextualizer.contextualize(doc, source)
    assert again == out, "contextualize must be deterministic for the same input"

    if fresh is not None:
        other = await fresh()
        check_plugin_identity("contextualizer", other)
        try:
            repeated = await other.contextualize(doc, source)
        finally:
            await other.aclose()
        assert repeated == out, (
            "a fresh instance reproduced different prefixes: cache the generated context by "
            "content, not by instance, or the same corpus will index differently on every run"
        )

    empty_doc = doc.model_copy(update={"pages": ()})
    assert await contextualizer.contextualize(empty_doc, []) == [], "empty document is a no-op"


def _chunks(doc: Document) -> list[Chunk]:
    """Two chunks from the document's own text, so a plugin cannot assume one page."""
    text = doc.text or "договор аренды помещения"
    return [
        Chunk(
            id=f"{doc.id}:0",
            document_id=doc.id,
            text=text[:400],
            order=0,
            page_from=0,
            page_to=0,
        ),
        Chunk(
            id=f"{doc.id}:1",
            document_id=doc.id,
            text=text[-400:],
            order=1,
            page_from=0,
            page_to=max(0, len(doc.pages) - 1),
        ),
    ]
