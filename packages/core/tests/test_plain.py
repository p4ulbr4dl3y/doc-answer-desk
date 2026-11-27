"""Stored markup as a reader reads it: one conversion, three shapes.

The defect these hold shut: a chunk that carries a table is `<table><tr><td>` markup, and a
screen that prints the chunk shows the tags instead of the numbers. Stripping the tags with
one regex is worse than it looks - it welds the cells of a row into a single string, so three
numbers become one.
"""

from __future__ import annotations

from ocrrag_core import (
    CELL_DIVIDER,
    EMPTY_CELL,
    ROW_MARK,
    Block,
    Document,
    Page,
    parse_tables,
    plain_block,
    plain_document,
    plain_markup,
    plain_text,
    table_grid,
    table_head,
    table_rows,
    tables_of,
)

ROW = "<table><tr><td>Долг</td><td>307</td><td>269</td></tr></table>"


def test_a_whole_table_reads_as_rows_of_divided_cells() -> None:
    assert plain_text(ROW) == f"{ROW_MARK}Долг{CELL_DIVIDER}307{CELL_DIVIDER}269"


def test_every_row_of_a_table_keeps_its_own_line() -> None:
    text = (
        "<table><tr><td>Долг</td><td>307</td><td>269</td></tr>"
        "<tr><td>Резерв</td><td>12</td><td>9</td></tr></table>"
    )

    assert plain_text(text).splitlines() == [
        f"{ROW_MARK}Долг{CELL_DIVIDER}307{CELL_DIVIDER}269",
        f"{ROW_MARK}Резерв{CELL_DIVIDER}12{CELL_DIVIDER}9",
    ]


def test_a_table_cut_in_half_still_reads_as_its_rows() -> None:
    # A chunk is cut to the retrieval budget and often stops inside a table: an unclosed
    # `<tr><td>` is the normal case, not a broken document.
    assert plain_text("10. Задолженность\n<table><tr><td>Долг</td><td>307") == (
        f"10. Задолженность\n{ROW_MARK}Долг{CELL_DIVIDER}307"
    )


def test_a_table_nested_in_a_paragraph_keeps_the_words_around_it() -> None:
    text = f"Таблица 1. {ROW} Всего по разделу."

    rows = f"{ROW_MARK}Долг{CELL_DIVIDER}307{CELL_DIVIDER}269"
    assert plain_text(text) == f"Таблица 1.\n{rows}\nВсего по разделу."


def test_a_leading_empty_cell_keeps_the_column_it_opens() -> None:
    # The corner of a two-level header is empty and its column is still the first one: the
    # value must not slide into it. What a *trailing* hole does is the next test's business.
    assert plain_text("<table><tr><th></th><th>31 декабря</th></tr></table>") == (
        f"{ROW_MARK}{EMPTY_CELL}{CELL_DIVIDER}31 декабря"
    )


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
        f"{ROW_MARK}Долг{CELL_DIVIDER}307{CELL_DIVIDER}269",
    ]


def test_table_rows_divides_cells_and_holds_the_empty_one_in_place() -> None:
    """Dropping the hole moved `B` under `A`'s neighbour: three values read as two (ADR-0118)."""
    (table,) = parse_tables("<table><tr><td>A</td><td></td><td>B</td></tr></table>")

    assert table_rows(table) == [f"{ROW_MARK}A{CELL_DIVIDER}{EMPTY_CELL}{CELL_DIVIDER}B"]
    # Without the mark the same row is what a spreadsheet column wants.
    assert table_rows(table, marked=False) == [f"A{CELL_DIVIDER}{EMPTY_CELL}{CELL_DIVIDER}B"]
    # A hole at the end of a row is not a column: the table simply ended there.
    (short,) = parse_tables("<table><tr><td>A</td><td>B</td><td></td></tr></table>")
    assert table_rows(short) == [f"{ROW_MARK}A{CELL_DIVIDER}B"]


def test_a_row_says_it_is_a_row_of_a_table_and_not_a_sentence() -> None:
    """Four values of two columns read as one long sentence without the mark (ADR-0098)."""
    assert plain_text(ROW).startswith(ROW_MARK)
    # And the mark is never a word: the divider still says where one cell ended.
    assert CELL_DIVIDER in plain_text(ROW)


def test_a_merged_cell_repeats_over_the_rows_it_covers() -> None:
    # A citation window shows one row. A row whose heading was a `rowspan` above it used to
    # read as "240 000" under nothing at all - the cell was declared on the row before.
    text = (
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        '<tr><td rowspan="2">Аренда</td><td>120 000</td></tr>'
        "<tr><td>240 000</td></tr></table>"
    )

    assert plain_text(text).splitlines()[2] == (f"{ROW_MARK}Аренда{CELL_DIVIDER}240 000")


def test_a_column_span_repeats_across_the_columns_it_covers() -> None:
    text = '<table><tr><td colspan="2">Итого</td><td>5</td></tr></table>'

    assert plain_text(text) == f"{ROW_MARK}Итого{CELL_DIVIDER}Итого{CELL_DIVIDER}5"


def test_a_row_with_no_body_cell_keeps_the_row_out_of_the_text() -> None:
    # A row of empty cells was never a record; its mark alone would be punctuation.
    assert plain_text("<table><tr><td></td><td> </td></tr></table>") == ""


def test_the_grid_repeats_a_merged_cell_over_the_area_it_covers() -> None:
    (table,) = parse_tables(
        "<table>"
        '<tr><td rowspan="2">Аренда</td><td>120 000</td></tr>'
        "<tr><td>240 000</td></tr>"
        "</table>"
    )

    assert table_grid(table) == [["Аренда", "120 000"], ["Аренда", "240 000"]]


def test_tables_of_finds_a_whole_table_a_cut_one_and_the_one_inside_a_paragraph() -> None:
    whole = "<table><tr><td>Долг</td><td>307</td></tr></table>"
    cut = "10. Задолженность\n<table><tr><td>Резерв</td><td>12"

    assert [table.rows[0].cells[0].text for table in tables_of(f"{whole} и {whole}")] == [
        "Долг",
        "Долг",
    ]
    # The tail of a chunk is a table the cut left open, and it is still a table: a screen
    # that draws rows needs the same rows the text printed.
    assert [table.rows[0].cells[0].text for table in tables_of(cut)] == ["Резерв"]
    assert tables_of("Просто абзац без таблиц.") == []


def test_tables_of_and_plain_text_agree_about_where_a_table_is() -> None:
    text = f"Таблица 1. {ROW} Всего по разделу."

    body = plain_text(text)

    for table in tables_of(text):
        for row in table_rows(table):
            assert row in body


def test_a_row_flagged_as_a_header_names_the_columns() -> None:
    (table,) = parse_tables(
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        "<tr><td>Аренда</td><td>120 000</td></tr></table>"
    )

    assert table_head(table) == ("Наименование", "Сумма")


def test_an_unflagged_first_row_names_columns_when_it_says_no_values() -> None:
    (table,) = parse_tables(
        "<table><tr><td>Показатель</td><td>Сумма</td></tr>"
        "<tr><td>Долг</td><td>307</td></tr>"
        "<tr><td>Резерв</td><td>12</td></tr></table>"
    )

    assert table_head(table) == ("Показатель", "Сумма")


def test_a_first_row_of_values_is_data_and_the_table_has_no_header() -> None:
    # Nothing above the numbers names them: "Сыр" is not a column called "Сыр", it is what
    # the column holds. A table whose first row says "Сыр | 228" is the first record of a
    # table, and printing it as a heading would put "Сыр" over a column of cheese.
    (table,) = parse_tables(
        "<table><tr><td>Сыр</td><td>228</td></tr><tr><td>Яблоки</td><td>43</td></tr></table>"
    )

    assert table_head(table) == ()


def test_one_row_is_its_own_record_and_not_a_header() -> None:
    (table,) = parse_tables("<table><tr><td>Аренда</td><td>120 000</td></tr></table>")

    assert table_head(table) == ()


def test_an_empty_cell_in_the_middle_keeps_its_column() -> None:
    """D1: four headings over three values put the date under «Пеня» (ADR-0118, rule 3)."""
    text = (
        "<table>"
        "<tr><th>Период</th><th>Сумма</th><th>Пеня</th><th>Срок оплаты</th></tr>"
        "<tr><td>Январь 2026</td><td>96 400</td><td></td><td>05.02.2026</td></tr>"
        "</table>"
    )

    rows = plain_text(text).splitlines()
    header = rows[0].split(CELL_DIVIDER)
    values = rows[1].split(CELL_DIVIDER)

    # The date is still the fourth value, under the fourth heading.
    assert len(values) == len(header) == 4
    assert values[0].removeprefix(ROW_MARK) == "Январь 2026"
    assert values[2] == EMPTY_CELL
    assert values[3] == "05.02.2026"


def test_a_row_of_nothing_but_empty_cells_is_not_a_record() -> None:
    assert plain_text("<table><tr><td></td><td> </td></tr></table>") == ""


def test_the_window_and_the_text_agree_about_an_empty_cell() -> None:
    table = (
        "<table><tr><th>Сумма</th><th>Пеня</th><th>Срок</th></tr>"
        "<tr><td>96 400</td><td></td><td>05.02.2026</td></tr></table>"
    )
    (parsed,) = parse_tables(table)

    line = table_rows(parsed)[1]

    # `table_row_window` finds a row by comparing what it prints, so a cell the text holds
    # open must be held open by the structure too, or the row would not be found at all.
    assert line in plain_text(table)
