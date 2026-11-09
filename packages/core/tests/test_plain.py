"""Stored markup as a reader reads it: one conversion, three shapes.

The defect these hold shut: a chunk that carries a table is `<table><tr><td>` markup, and a
screen that prints the chunk shows the tags instead of the numbers. Stripping the tags with
one regex is worse than it looks - it welds the cells of a row into a single string, so three
numbers become one.
"""

from __future__ import annotations

from ocrrag_core import (
    CELL_DIVIDER,
    Block,
    Document,
    Page,
    parse_tables,
    plain_block,
    plain_document,
    plain_markup,
    plain_text,
    table_rows,
)

ROW = "<table><tr><td>Долг</td><td>307</td><td>269</td></tr></table>"


def test_a_whole_table_reads_as_rows_of_divided_cells() -> None:
    assert plain_text(ROW) == f"Долг{CELL_DIVIDER}307{CELL_DIVIDER}269"


def test_every_row_of_a_table_keeps_its_own_line() -> None:
    text = (
        "<table><tr><td>Долг</td><td>307</td><td>269</td></tr>"
        "<tr><td>Резерв</td><td>12</td><td>9</td></tr></table>"
    )

    assert plain_text(text).splitlines() == [
        f"Долг{CELL_DIVIDER}307{CELL_DIVIDER}269",
        f"Резерв{CELL_DIVIDER}12{CELL_DIVIDER}9",
    ]


def test_a_table_cut_in_half_still_reads_as_its_rows() -> None:
    # A chunk is cut to the retrieval budget and often stops inside a table: an unclosed
    # `<tr><td>` is the normal case, not a broken document.
    assert plain_text("10. Задолженность\n<table><tr><td>Долг</td><td>307") == (
        f"10. Задолженность\nДолг{CELL_DIVIDER}307"
    )


def test_a_table_nested_in_a_paragraph_keeps_the_words_around_it() -> None:
    text = f"Таблица 1. {ROW} Всего по разделу."

    rows = f"Долг{CELL_DIVIDER}307{CELL_DIVIDER}269"
    assert plain_text(text) == f"Таблица 1.\n{rows}\nВсего по разделу."


def test_an_empty_cell_does_not_open_a_row_with_a_divider() -> None:
    assert plain_text("<table><tr><th></th><th>31 декабря</th></tr></table>") == "31 декабря"


def test_a_row_reads_the_same_from_cells_as_from_markup() -> None:
    # The two paths must agree: a block whose engine filled `tables` and one whose markup is
    # all there is are the same table, and the reader must not be able to tell them apart.
    table = parse_tables(ROW)[0]
    with_cells = Block(id="b", text=ROW, tables=(table,))
    markup_only = Block(id="b", text=ROW)

    assert plain_block(with_cells) == plain_block(markup_only) == plain_text(ROW)


def test_a_block_without_tables_reads_as_its_text_without_markup() -> None:
    block = Block(id="b", text="Срок &mdash; бессрочно<br/>Оплата — по счёту")

    assert plain_block(block) == "Срок — бессрочно\nОплата — по счёту"


def test_markup_leaves_the_heading_marker_and_the_column_split_behind() -> None:
    assert plain_markup("## Обращение к акционерам") == "Обращение к акционерам"
    assert plain_markup("доход , тыс. руб.") == "доход, тыс. руб."


def test_a_document_reads_block_after_block_page_after_page() -> None:
    document = Document(
        id="d",
        source="act.txt",
        content_hash="hash",
        pages=(
            Page(index=0, blocks=(Block(id="a", text="Первый"),)),
            Page(index=1, blocks=(Block(id="b", text=ROW),)),
        ),
    )

    assert plain_document(document).splitlines() == [
        "Первый",
        f"Долг{CELL_DIVIDER}307{CELL_DIVIDER}269",
    ]


def test_table_rows_divides_cells_and_drops_the_empty_ones() -> None:
    (table,) = parse_tables("<table><tr><td>A</td><td></td><td>B</td></tr></table>")

    assert table_rows(table) == [f"A{CELL_DIVIDER}B"]
