"""Table markup -> cells: the single parse on the ingest path (ADR-0031)."""

from __future__ import annotations

from ocrrag_core import Block, Document, Page
from ocrrag_lib_uocr_format import attach_tables, parse_tables


def _texts(table) -> list[list[str]]:
    return [[cell.text for cell in row.cells] for row in table.rows]


def test_parses_rows_and_cells_in_order() -> None:
    tables = parse_tables(
        "<table><tr><td>A</td><td>B</td></tr><tr><td>C</td><td>D</td></tr></table>"
    )

    assert len(tables) == 1
    assert _texts(tables[0]) == [["A", "B"], ["C", "D"]]


def test_keeps_every_table_in_emission_order() -> None:
    tables = parse_tables(
        "<table><tr><td>first</td></tr></table><table><tr><td>second</td></tr></table>"
    )

    assert [_texts(table) for table in tables] == [[["first"]], [["second"]]]


def test_reads_spans_from_quoted_single_and_bare_attributes() -> None:
    (table,) = parse_tables(
        "<table><tr><td rowspan=\"2\" colspan=3>A</td><td colspan='2'>B</td></tr></table>"
    )

    first, second = table.rows[0].cells
    assert (first.rowspan, first.colspan) == (2, 3)
    assert (second.rowspan, second.colspan) == (1, 2)


def test_clamps_a_zero_span_to_one() -> None:
    (table,) = parse_tables('<table><tr><td rowspan="0">A</td></tr></table>')

    assert table.rows[0].cells[0].rowspan == 1


def test_th_is_a_header_and_td_is_not() -> None:
    (table,) = parse_tables("<table><tr><th>Порода</th><td>Клен</td></tr></table>")

    header, data = table.rows[0].cells
    assert header.header is True
    assert data.header is False


def test_cell_text_keeps_lines_and_decodes_markup() -> None:
    (table,) = parse_tables(
        "<table><tr><td>53.388793<br/>49.486941 &amp; <b>точка</b>&nbsp;A</td></tr></table>"
    )

    assert table.rows[0].cells[0].text == "53.388793\n49.486941 & точка\u00a0A"


def test_a_value_keeps_the_space_inside_it() -> None:
    """`1 200` is one number, and a plain space in it is a place the line may break (D2)."""
    (table,) = parse_tables("<table><tr><td>1&nbsp;200</td><td>40 608</td></tr></table>")

    assert table.rows[0].cells[0].text == "1\u00a0200"
    # A run of ordinary spaces is still markup noise and collapses to one.
    assert table.rows[0].cells[1].text == "40 608"


def test_collapses_horizontal_space_but_keeps_paragraph_breaks() -> None:
    (table,) = parse_tables(
        "<table><tr><td>  первая   строка<br/><br/><br/>вторая\tстрока  </td></tr></table>"
    )

    assert table.rows[0].cells[0].text == "первая строка\n\nвторая строка"


def test_malformed_or_empty_tables_are_skipped() -> None:
    assert parse_tables("<table><tr><td>без конца") == ()
    assert parse_tables("<table><tr></tr></table>") == ()
    assert parse_tables("просто текст") == ()


def _document(*blocks: Block) -> Document:
    return Document(
        id="doc-1",
        source="doc.jsonl",
        content_hash="0" * 64,
        pages=(Page(index=0, width=10, height=10, blocks=blocks),),
    )


def test_attach_tables_fills_only_table_blocks() -> None:
    text = Block(id="b1", type="text", text="абзац")
    table = Block(id="b2", type="table", text="<table><tr><td>A</td></tr></table>")
    continued = Block(id="b3", type="table", text="<table><tr><td>B</td></tr></table>")
    doc = Document(
        id="doc-1",
        source="doc.jsonl",
        content_hash="0" * 64,
        pages=(
            Page(index=0, blocks=(text, table)),
            Page(index=1, blocks=(continued,)),
        ),
    )

    attached = attach_tables(doc)

    assert attached.pages[0].blocks[0] == text
    assert attached.pages[0].blocks[1].tables[0].rows[0].cells[0].text == "A"
    assert attached.pages[1].blocks[0].tables[0].rows[0].cells[0].text == "B"


def test_attach_tables_is_idempotent() -> None:
    doc = attach_tables(
        _document(Block(id="b1", type="table", text="<table><tr><td>A</td></tr></table>"))
    )

    assert attach_tables(doc) is doc


def test_attach_tables_returns_the_same_document_when_nothing_changed() -> None:
    doc = _document(Block(id="b1", type="text", text="абзац"))

    assert attach_tables(doc) is doc
