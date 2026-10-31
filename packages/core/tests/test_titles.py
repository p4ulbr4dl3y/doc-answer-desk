"""The document title: one deterministic extraction, no guessing (ADR-0032)."""

from __future__ import annotations

from ocrrag_core import Block, Page, document_title, normalize_title


def _page(*blocks: Block) -> Page:
    return Page(index=0, blocks=blocks)


def test_the_first_title_block_wins_in_reading_order() -> None:
    pages = (
        _page(Block(id="b1", type="text", text="шапка"), Block(id="b2", type="title", text="Акт")),
        _page(Block(id="b3", type="title", text="Приложение")),
    )

    assert document_title(pages) == "Акт"


def test_no_title_block_means_no_title() -> None:
    pages = (_page(Block(id="b1", type="text", text="Акт подписан")),)

    assert document_title(pages) == ""


def test_a_running_header_is_not_a_title() -> None:
    pages = (_page(Block(id="b1", type="header", text="Приказ № 912")),)

    assert document_title(pages) == ""


def test_an_unusable_title_is_skipped_for_the_next_one() -> None:
    pages = (
        _page(
            Block(id="b1", type="title", text="   "),
            Block(id="b2", type="title", text="<table>"),
            Block(id="b3", type="title", text="Настоящий акт"),
        ),
    )

    assert document_title(pages) == "Настоящий акт"


def test_normalize_collapses_whitespace_and_keeps_case() -> None:
    assert (
        normalize_title("  ЛИЦЕНЗИЯ\n  № 2063\tот 07.04.2016 ") == "ЛИЦЕНЗИЯ № 2063 от 07.04.2016"
    )


def test_normalize_drops_control_characters() -> None:
    assert normalize_title("Акт\x00\x1f приёма") == "Акт приёма"


def test_normalize_rejects_what_is_not_a_title() -> None:
    assert normalize_title("") == ""
    assert normalize_title("   ") == ""
    assert normalize_title("№ 2063") == "", "a number alone names nothing"
    assert normalize_title("<b>Акт</b>") == "", "markup is not text"
    assert normalize_title("а" * 301) == "", "a paragraph is not a title"
