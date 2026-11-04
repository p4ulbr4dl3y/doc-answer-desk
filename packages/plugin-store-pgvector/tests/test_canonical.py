"""Canonical page mapping: the IR round-trips through the page rows without a database."""

from __future__ import annotations

from ocrrag_core.types import Block, Document, Page
from ocrrag_plugin_store_pgvector import canonical, mapping


def _document(*, ordered: bool) -> Document:
    return Document(
        id="doc-ordered",
        source="scan.pdf",
        content_hash="a" * 64,
        pages=(
            Page(
                index=0,
                width=2480,
                height=3508,
                blocks=(Block(id="doc-ordered:0", text="one"),),
                ordered=ordered,
            ),
            Page(
                index=1,
                width=2480,
                height=3508,
                blocks=(Block(id="doc-ordered:1", text="two"),),
            ),
        ),
    )


def test_the_engine_reading_order_survives_the_page_rows() -> None:
    """`ordered` is a claim, not a hint: dropping it makes a chunker undo the edit."""
    document = _document(ordered=True)

    page_rows, block_rows, table_rows, cell_rows = canonical._canonical_rows("ns", document)
    # `_canonical_rows` builds full INSERT tuples; `mapping.pages` consumes the narrower
    # column lists that `canonical.document` selects.
    restored = mapping.pages(
        [(row[2], row[3], row[4], row[6]) for row in page_rows],
        [(row[2], row[3], row[5], row[6], row[7], row[8]) for row in block_rows],
        table_rows,
        cell_rows,
    )

    assert [page.ordered for page in restored] == [True, False]
    assert restored == document.pages
