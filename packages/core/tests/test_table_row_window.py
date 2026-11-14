"""The table a fragment prints, as columns a reader can name (ADR-0118).

The defect these hold shut: a fragment prints a table as rows of divided cells, and those
rows are all the reader gets. "307" under `Сумма` and "307" under `Пеня` are the same four
characters; the number is only a fact when the column above it travels with it. The
structure is already in the chunk, so nothing here retrieves or parses anything twice.

The second defect is the window: the text shows several rows, and handing the reader one of
them would be less than the paragraph it replaced. So the window carries every row the text
shows - and only rows the cut did not go through.
"""

from __future__ import annotations

from ocrrag_core import TableRowWindow, match_window, plain_text, table_row_window

TABLE = (
    "<table>"
    "<tr><th>Наименование</th><th>Сумма</th><th>Пеня</th></tr>"
    "<tr><td>Аренда</td><td>120 000</td><td>—</td></tr>"
    "<tr><td>Долг</td><td>307</td><td>269</td></tr>"
    "</table>"
)

LONG = (
    "<table><tr><th>Период</th><th>Сумма</th></tr>"
    + "".join(f"<tr><td>Месяц {i}</td><td>{i * 10}</td></tr>" for i in range(1, 41))
    + "</table>"
)


def _window(text: str, claim: str, limit: int = 220) -> TableRowWindow | None:
    return table_row_window(text, window=match_window(text, claim=claim, limit=limit))


def test_the_rows_a_fragment_shows_travel_with_the_headings_of_their_columns() -> None:
    window = _window(TABLE, "долг")

    assert window == TableRowWindow(
        header=("Наименование", "Сумма", "Пеня"),
        rows=(("Аренда", "120 000", "—"), ("Долг", "307", "269")),
        index=0,
        total=2,
    )


def test_a_window_from_the_middle_of_a_table_says_where_it_is() -> None:
    text = f"{'Пролог про оплату. ' * 150}\n{LONG}"
    body = plain_text(text)

    window = table_row_window(text, window=body[body.index("| Месяц 38") :][:40])

    assert window is not None
    # "строка 38 из 40" is printed from these two numbers; without them a fragment from the
    # middle of a table reads as its beginning.
    assert (window.index, window.total) == (37, 40)
    assert window.rows[0] == ("Месяц 38", "380")
    # The headings travel even though the window does not contain them: they are the names of
    # the columns the shown row fills, and `table_head` answers for the whole table, not for
    # the window. Without this assertion a copied window from the tail of a table was believed
    # to lose its column names, and a wire field `head` was proposed for a gap that was not
    # there (ADR-0118). The window on the wire carries them; the client prints them first.
    assert window.header == ("Период", "Сумма")


def test_a_row_the_cut_went_through_is_not_a_row() -> None:
    # Half a record drawn as a grid row would invent the values it does not have. The row is
    # left out, and the fragment prints the text it printed before.
    text = f"{'Пролог про оплату. ' * 150}\n{LONG}"
    body = plain_text(text)
    cut = "…" + body[body.index("| Месяц 38") :][:25]

    assert table_row_window(text, window=cut) is None


def test_a_window_that_starts_before_the_table_keeps_the_table_rows_it_shows() -> None:
    text = f"Показатели за год.\n{LONG}"

    window = _window(text, "месяц 2", limit=200)

    assert window is not None
    assert window.header == ("Период", "Сумма")
    assert window.index == 0
    assert window.rows[0] == ("Месяц 1", "10")


def test_a_value_in_the_claim_picks_the_row_it_belongs_to() -> None:
    # "000" is in both sums; a claim that is the value itself must not explain the row above
    # it just because that row came first.
    table = (
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        "<tr><td>Аренда</td><td>120 000</td></tr>"
        "<tr><td>Аренда</td><td>240 000</td></tr></table>"
    )

    window = _window(table, "240 000")

    assert window is not None
    assert window.rows[-1] == ("Аренда", "240 000")
    assert window.total == 2


def test_a_cell_that_itself_holds_the_divider_still_finds_its_row() -> None:
    # A row is matched by what it prints, and both sides of that comparison are built by the
    # same walk: a `·` inside a cell cannot shift the columns it lands in.
    table = (
        "<table><tr><th>Условие</th><th>Сумма</th></tr>"
        "<tr><td>Ставка · 5%</td><td>307</td></tr></table>"
    )

    window = _window(table, "ставка")

    assert window is not None
    assert window.rows == (("Ставка · 5%", "307"),)


def test_a_match_in_prose_is_not_a_table_row() -> None:
    text = "Долг за аренду вырос вдвое."
    assert table_row_window(text, window=text) is None


def test_a_table_cut_by_the_chunk_budget_still_finds_its_rows() -> None:
    # A chunk stops where the budget ended, often inside the last row: the rows before the
    # cut are still rows, and a window over one of them is still a window.
    cut = "<table><tr><th>Наименование</th><th>Сумма</th></tr><tr><td>Долг</td><td>307"

    window = _window(cut, "долг")

    assert window == TableRowWindow(rows=(("Долг", "307"),), index=0, total=1)


def test_a_table_with_no_header_says_so_by_its_empty_header() -> None:
    table = "<table><tr><td>Сыр</td><td>228</td></tr><tr><td>Яблоки</td><td>43</td></tr></table>"

    window = _window(table, "яблоки")

    # The first row is the first record, not a heading over it: a table of words and numbers
    # has no column names, and borrowing a record as one would put "Сыр" over a column.
    assert window is not None
    assert window.header == ()
    assert window.rows == (("Сыр", "228"), ("Яблоки", "43"))
    assert window.index == 0


def test_a_window_that_did_not_come_from_the_text_carries_nothing() -> None:
    # A client passing a window from another chunk gets no structure rather than structure
    # of the wrong table.
    assert table_row_window(TABLE, window="| Чужой\u00a0·\u00a0строке") is None


def test_a_window_of_the_head_of_a_table_is_still_a_table() -> None:
    # Dense retrieval answers whether or not it shares a word: the window is then the head
    # of the chunk, and if that head is a table the rows it shows are still rows.
    window = table_row_window(TABLE, window=match_window(TABLE, claim="квантовый компьютер"))

    assert window is not None
    assert window.rows == (("Аренда", "120 000", "—"), ("Долг", "307", "269"))


def test_without_a_window_there_is_nothing_to_describe() -> None:
    assert table_row_window(TABLE, window="") is None
    assert table_row_window("", window="| Долг") is None


def test_yo_and_e_are_the_same_letter_in_the_claim() -> None:
    table = (
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        "<tr><td>Пеня</td><td>269</td></tr></table>"
    )

    window = _window(table, "пеня")

    assert window is not None
    assert window.rows == (("Пеня", "269"),)


def test_a_merged_cell_repeats_over_the_rows_it_covers_and_both_travel() -> None:
    # A fragment that shows both records of a merged cell shows the value twice, and that is
    # not a duplicate to be cleaned: it is the same heading over two records (ADR-0098).
    table = (
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        '<tr><td rowspan="2">Аренда</td><td>120 000</td></tr>'
        "<tr><td>240 000</td></tr></table>"
    )

    window = _window(table, "аренда")

    assert window is not None
    assert window.rows == (("Аренда", "120 000"), ("Аренда", "240 000"))
