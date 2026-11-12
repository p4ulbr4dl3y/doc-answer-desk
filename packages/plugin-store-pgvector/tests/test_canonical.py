"""Canonical page mapping: the IR round-trips through the page rows without a database."""

from __future__ import annotations

import math
from typing import cast

import pytest
from ocrrag_core.types import Block, Document, Page
from ocrrag_plugin_store_pgvector import canonical, mapping
from ocrrag_plugin_store_pgvector.store import PgVectorStore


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


# --- vector literal --------------------------------------------------------
# The embedding goes into SQL as text, so a bad vector must fail here, where the message
# still names the document, and not as a database error two layers down.


def _store(dim: int = 8) -> PgVectorStore:
    """Only `vector_literal` is under test, and it reads nothing but `dim`."""
    store = object.__new__(PgVectorStore)
    store.dim = dim
    return cast(PgVectorStore, store)


def test_a_vector_literal_keeps_every_finite_value() -> None:
    store = _store(dim=3)
    assert mapping.vector_literal(store, [0.5, -2, 1e-9]) == "[0.5,-2.0,1e-09]"


def test_a_vector_of_the_wrong_width_is_refused_before_the_query() -> None:
    with pytest.raises(ValueError, match=r"vector dim 2 != store dim 8"):
        mapping.vector_literal(_store(dim=8), [0.1, 0.2])
    with pytest.raises(ValueError, match=r"vector dim 3 != store dim 2"):
        mapping.vector_literal(_store(dim=2), [0.1, 0.2, 0.3])


def test_a_non_finite_embedding_is_refused_before_the_query() -> None:
    """Postgres accepts `NaN` in a vector column and then ranks it above every real hit."""
    with pytest.raises(ValueError, match="embedding contains a non-finite value"):
        mapping.vector_literal(_store(dim=2), [0.1, math.inf])
    with pytest.raises(ValueError, match="embedding contains a non-finite value"):
        mapping.vector_literal(_store(dim=2), [0.1, -math.inf])
    with pytest.raises(ValueError, match="embedding contains a non-finite value"):
        mapping.vector_literal(_store(dim=2), [math.nan, 0.2])
