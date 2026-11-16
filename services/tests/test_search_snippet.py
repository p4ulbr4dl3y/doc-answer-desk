"""The window a search hit travels with: what the screen prints, and why."""

from __future__ import annotations

from ocrrag_core import CELL_DIVIDER, Chunk, Hit
from ocrrag_core.snippet import LEAD_CHARS, SNIPPET_CHARS
from ocrrag_services.service import SearchHit


def _hit(text: str) -> Hit:
    return Hit(
        chunk=Chunk(
            id="chunk-1",
            document_id="doc-1",
            text=text,
            order=0,
            page_from=3,
            page_to=4,
        ),
        score=0.5,
        score_kind="cosine",
    )


def test_a_hit_short_enough_is_its_own_window() -> None:
    short = _hit("Инструкция по охране труда. Сроки оплаты — до 1 марта.")

    made = SearchHit.from_hit(short, claim="сроки оплаты")

    assert made.snippet == short.chunk.text
    assert made.text == short.chunk.text


def test_the_window_reaches_the_words_the_query_matched() -> None:
    # A chunk starts where the previous one ended: nine hundred characters of an argument
    # somebody else was having, then the sentence that answers this query.
    text = (
        "Преамбула без отношения к делу. " * 30
        + "\nСроки оплаты поставщику — тридцать дней.\n"
        + "Дальнейшие разъяснения. " * 30
    )

    made = SearchHit.from_hit(_hit(text), claim="сроки оплаты")

    assert "Сроки оплаты" in made.snippet
    assert len(made.snippet) <= SNIPPET_CHARS + 2
    # The chunk stays available in full: the window is what the row prints, not what the
    # index keeps.
    assert made.text == text


def test_a_query_the_window_cannot_place_falls_back_to_the_head() -> None:
    # Dense retrieval answers with the nearest chunk whether or not it shares a word with
    # the query; the window then cannot be chosen by stem and says so by being the head.
    text = "Первый абзац. " * 60

    made = SearchHit.from_hit(_hit(text), claim="квантовый компьютер")

    assert made.snippet.startswith("Первый абзац.")
    assert made.snippet.endswith("…")


def test_the_window_puts_the_matched_words_in_the_first_line() -> None:
    # What the row guarantees: four lines and the mark inside them. The window opens at most
    # `LEAD_CHARS` before the words (snapped to a sentence start when one is right there), so
    # no clamp short of two lines can hide what the row claims to have found.
    text = (
        "Первое предложение преамбулы. "
        "Второе предложение преамбулы. "
        "Сроки оплаты поставщику — тридцать дней. "
        + "Дальнейшие разъяснения порядка расчётов. "
        * 40
    )

    made = SearchHit.from_hit(_hit(text), claim="сроки оплаты")

    assert made.snippet.startswith("Первое предложение")
    assert made.snippet.find("Сроки оплаты") <= LEAD_CHARS + 2
    # Nothing was invented: the window is a slice of the chunk, and the ellipsis is only
    # there when the chunk continues past it.
    assert made.snippet.rstrip("…") in made.text


def test_the_window_opens_near_the_words_when_they_are_deep() -> None:
    text = (
        "Преамбула без отношения к делу. " * 30 + "Сроки оплаты — тридцать дней. " + "Дальше. " * 50
    )

    made = SearchHit.from_hit(_hit(text), claim="сроки оплаты")

    assert made.snippet.startswith("…Сроки оплаты")
    assert made.snippet.find("Сроки оплаты") <= LEAD_CHARS + 2


def test_the_window_never_shows_the_markup_of_a_table() -> None:
    # A chunk that holds a table is `<table><tr><td>` markup: a 220-character window spent on
    # tags shows the reader none of the numbers the row claims to have found.
    text = "<table><tr><td>Долг</td><td>20417</td><td>458</td></tr></table>" * 8

    made = SearchHit.from_hit(_hit(text), claim="долг")

    assert "<td" not in made.snippet
    assert "<td" not in made.snippet_plain
    assert "<td" not in made.text_plain
    assert "20417" in made.snippet
    assert made.snippet_plain == made.snippet, "the window is cut from plain text already"


def test_a_plain_window_keeps_the_cells_of_a_row_apart() -> None:
    text = "Таблица 1\n<table><tr><td>Долг</td><td>307</td><td>269</td></tr></table>"

    made = SearchHit.from_hit(_hit(text))

    assert f"307{CELL_DIVIDER}269" in made.snippet_plain
    assert made.snippet_plain.startswith("Таблица 1")


def test_match_is_decided_from_the_displayed_window(monkeypatch) -> None:
    # The chunk contains the query but the displayed window does not; the server must not
    # send a positive flag for words the reader cannot see.
    monkeypatch.setattr(
        "ocrrag_services.search_views.match_window", lambda *args, **kwargs: "Начало."
    )
    made = SearchHit.from_hit(_hit("Начало. Оплата находится в другом месте."), claim="оплата")
    assert made.matched is False


def test_matching_uses_the_window_selector_stems() -> None:
    made = SearchHit.from_hit(_hit("Сроки оплаты и поставки."), claim="поставку")
    assert made.matched is True
    assert SearchHit.from_hit(_hit("Сроки оплаты."), claim="экология").matched is False
    assert SearchHit.from_hit(_hit("Сроки оплаты.")).matched is True


def test_a_row_over_a_table_says_it_is_a_table() -> None:
    """A row of a table is not a sentence, and the screen must be able to say so."""
    table = (
        "<table><tr><td>Наименование</td><td>Сумма</td></tr>"
        "<tr><td>Аренда</td><td>120</td></tr></table>"
    )

    made = SearchHit.from_hit(_hit(table), claim="аренда")

    assert made.table is True
    assert made.snippet_plain.startswith("| ")
    prose = SearchHit.from_hit(_hit("Аренда подорожала вдвое."), claim="аренда")
    assert prose.table is False


def test_a_hit_over_a_table_carries_the_rows_with_their_headings() -> None:
    table = (
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        "<tr><td>Аренда</td><td>120 000</td></tr>"
        "<tr><td>Долг</td><td>307</td></tr></table>"
    )

    made = SearchHit.from_hit(_hit(table), claim="долг")

    assert made.table_row is not None
    assert made.table_row.header == ("Наименование", "Сумма")
    # A fragment is a window, not a line: both records the snippet prints travel, because
    # a single row would hand the reader less than the paragraph it replaced (ADR-0118).
    assert made.table_row.rows == (("Аренда", "120 000"), ("Долг", "307"))
    assert (made.table_row.index, made.table_row.total) == (0, 2)
    # The text stays exactly what it was: the structure is a second reading of the same
    # rows, not a replacement for the string a client already prints and copies.
    assert "| Долг" in made.snippet_plain


def test_the_rows_sent_are_the_rows_the_snippet_prints() -> None:
    # Forty rows are longer than the row budget: the snippet keeps a window of them, and the
    # window - not the chunk - is what the structure describes (ADR-0118).
    rows = "".join(f"<tr><td>Месяц {i}</td><td>{i * 10}</td></tr>" for i in range(1, 41))
    table = f"<table><tr><th>Период</th><th>Сумма</th></tr>{rows}</table>"

    # The claim is a value, so the window lands on the row that holds it and not on the
    # first row whose word it shares.
    made = SearchHit.from_hit(_hit(table), claim="390")

    window = made.table_row
    assert window is not None
    assert window.total == 40
    assert 0 < len(window.rows) < window.total
    # The window opens inside the table, and `index` says where: without it a fragment from
    # the middle of a table is indistinguishable from its beginning.
    assert window.index > 0
    assert window.rows[-1] == ("Месяц 40", "400")
    for cells in window.rows:
        line = "| " + CELL_DIVIDER.join(cells)
        assert line in made.snippet_plain


def test_a_chunk_of_nothing_but_a_table_still_carries_its_rows() -> None:
    # Without a claim the window is the head of the chunk, and when the chunk *is* a table
    # the head is its rows: the fragment prints them, so it says what they are.
    table = "<table><tr><td>Долг</td><td>307</td></tr></table>"

    made = SearchHit.from_hit(_hit(table))

    assert made.table_row is not None
    assert made.table_row.rows == (("Долг", "307"),)


def test_a_wide_table_hit_keeps_a_structured_row_instead_of_cutting_at_an_abbreviation() -> None:
    table = (
        "<p>Отчет по продажам с 01.01.2025 по 31.12.2025</p>"
        "<table>"
        "<tr><th>П/П</th><th>Номенклатура</th><th>Количество продаж</th>"
        "<th>Себ-ть</th><th>Сумма розничная</th><th>Прибыль</th>"
        "<th>Прибыль,%</th><th>Оборот,%</th><th>Наценка,%</th><th>К. об.</th></tr>"
        "<tr><td>1</td><td>(кол-во позиций: 186)</td><td>186,000</td>"
        "<td>18 673,00</td><td>21 905,10</td><td>3 232,10</td>"
        "<td>14,76</td><td>100,00</td><td>17,31</td><td>1,17</td></tr>"
        "</table>"
    )

    made = SearchHit.from_hit(_hit(table), claim="отчет по продажам")

    assert made.table is True
    assert made.table_row is not None
    assert made.table_row.header[-1] == "К. об."
    assert made.table_row.rows == (
        (
            "1",
            "(кол-во позиций: 186)",
            "186,000",
            "18 673,00",
            "21 905,10",
            "3 232,10",
            "14,76",
            "100,00",
            "17,31",
            "1,17",
        ),
    )
    assert not made.snippet_plain.endswith("....")
