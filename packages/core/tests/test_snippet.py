"""The passage a citation shows.

The rule used to be "the first 280 characters of the chunk", which is where the previous
chunk stopped, not where this answer's evidence is. These tests hold the replacement: a
window around the sentence that cited the chunk, bounded, and honest about its cuts.
"""

from __future__ import annotations

from ocrrag_core import ELLIPSIS, SNIPPET_CHARS, citation_snippet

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
