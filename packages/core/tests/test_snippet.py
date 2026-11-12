"""The passage a citation shows.

The rule used to be "the first 280 characters of the chunk", which is where the previous
chunk stopped, not where this answer's evidence is. These tests hold the replacement: a
window around the sentence that cited the chunk, bounded, and honest about its cuts.
"""

from __future__ import annotations

from ocrrag_core import ELLIPSIS, SNIPPET_CHARS, citation_snippet
from ocrrag_core.snippet import has_match, has_table_row, match_window, word_stem

PARAGRAPH = (
    "Стороны заключили договор аренды складского помещения. "
    "Арендатор платит сто рублей за квадратный метр в месяц. "
    "Арендодатель отвечает за состояние кровли и ворот. "
)
CHUNK = PARAGRAPH * 12


def test_a_short_chunk_is_shown_whole():
    assert citation_snippet("Штраф пятьсот рублей.") == "Штраф пятьсот рублей."


def test_the_window_contains_the_sentence_that_matched_the_claim():
    snippet = citation_snippet(CHUNK, claim="сколько платит арендатор за метр")
    assert "сто рублей" in snippet
    assert len(snippet) <= SNIPPET_CHARS + 2, "two ellipses, not a runaway quote"


def test_a_window_that_was_cut_says_so_on_both_sides():
    snippet = citation_snippet(CHUNK, claim="сколько платит арендатор за метр")
    assert snippet.startswith("…"), "text before the window was dropped"
    assert snippet.endswith("…"), "text after the window was dropped"


def test_the_cited_sentence_is_not_buried_at_the_bottom_of_the_window():
    claim = "арендодатель отвечает за кровлю"
    snippet = citation_snippet(CHUNK, claim=claim)
    anchor = snippet.index("Арендодатель отвечает")
    assert anchor < len(snippet) / 2, "a quote that only reaches the sentence at its end is a tease"


def test_without_a_claim_the_head_is_the_window():
    snippet = citation_snippet(CHUNK)
    assert snippet.startswith("Стороны заключили")
    assert len(snippet) <= SNIPPET_CHARS + 1


def test_the_head_ends_on_a_sentence_rather_than_mid_word():
    snippet = citation_snippet(CHUNK)
    assert snippet.endswith("…")
    assert snippet[:-1].endswith("."), "cut between sentences, not inside a word"


def test_a_claim_the_chunk_does_not_mention_falls_back_to_the_head():
    snippet = citation_snippet(CHUNK, claim="котировки акций на бирже")
    assert snippet.startswith("Стороны заключили")


def test_a_single_unit_longer_than_the_budget_is_cut_at_a_word():
    table = "| наименование | количество | цена | сумма | " * 40
    snippet = citation_snippet(table, claim="наименование количество")
    assert len(snippet) <= SNIPPET_CHARS + 1
    assert not snippet[:-1].endswith(" ")


def test_an_empty_fragment_stays_empty():
    assert citation_snippet("   \n  ") == ""


def test_the_limit_is_the_caller_s():
    snippet = citation_snippet(CHUNK, limit=200)
    assert len(snippet) <= 202


def test_a_unit_larger_than_the_window_is_cut_around_the_match() -> None:
    # A table row taller than a window: cutting its head shows a column of numbers and
    # hides the words that made it a hit.
    cells = " ".join(str(number) for number in range(400))
    row = f"{cells} сроки оплаты поставщику {cells}"
    text = row + "\n" + "Хвост фрагмента. " * 5

    quote = citation_snippet(text, claim="сроки оплаты")

    assert "сроки оплаты" in quote
    assert len(quote) <= SNIPPET_CHARS + 2
    assert quote.startswith(ELLIPSIS)


# The pairs `apps/web/src/lib/match.test.ts` lists against the browser's copy of the rule.
# A row the server calls an exact match must be a row the screen can mark, or the search
# says «Найдено» and shows nothing highlighted (ADR-0097).
SAME_WORD = [
    ("Аренда помещения", "арендная плата"),
    ("Оплачивать ежемесячно", "оплата"),
    ("Поставками занимается отдел", "поставка"),
    ("Срок оплаты — 11 месяцев", "сроки"),
    ("Еще один пункт", "ещё"),
    ("Всё имущество", "все"),
]
DIFFERENT_WORDS = [
    ("Конденсат в отчёте", "ндс"),
    ("Наклонная поверхность", "клон"),
]


def test_a_word_and_its_own_inflection_are_one_word() -> None:
    # One letter off the end, four from the start: «арендная» and «аренда» both reach
    # «арен». Four letters as typed kept «аренд» and «арен» apart, and a query for
    # «арендная плата» then matched a passage the row could not highlight.
    for text, query in SAME_WORD:
        assert has_match(text, query), (text, query)


def test_a_four_letter_acronym_is_not_a_word_inside_another() -> None:
    for text, query in DIFFERENT_WORDS:
        assert not has_match(text, query), (text, query)


def test_the_folded_letter_is_one_letter() -> None:
    assert word_stem("ещё") == word_stem("Еще") == "еще"
    assert word_stem("Всё") == word_stem("все") == "все"


def test_a_window_over_a_table_says_it_is_a_table() -> None:
    """A row prints as values divided by a mark; a window must not read as a sentence."""
    table = "<table><tr><td>Долг</td><td>307</td></tr></table>"
    prose = "Долг вырос до 307 тысяч рублей."

    assert has_table_row(match_window(table, claim="долг")) is True
    assert has_table_row(match_window(prose, claim="долг")) is False
