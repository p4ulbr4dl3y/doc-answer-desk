"""Parser against pages the real checkpoint produced (see `fixtures/` for provenance)."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_plugin_ocr_unlimited import parser
from ocrrag_plugin_ocr_unlimited.parser import ParseError

FIXTURES = Path(__file__).parent / "fixtures"


def _raw(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# E1: `ecology__mnr-gov-ru__1-26-63c1f480.pdf`, page 1 — header, texts, picture, two tables,
# footers, page number.
def test_page_with_tables_keeps_structure() -> None:
    pages = parser.parse_pages(_raw("ecology_akt_1_26_p1.txt"))

    assert len(pages) == 1
    assert pages[0].index == 0
    assert len(pages[0].blocks) == 12

    types = [block.type for block in pages[0].blocks]
    assert types == [
        "header",
        "text",
        "figure",
        "title",
        "text",
        "text",
        "table",
        "title",
        "table",
        "footer",
        "footer",
        "page_number",
    ]

    first_table = pages[0].blocks[6]
    assert "<table><tr><td>Участковое лесничество</td>" in first_table.text
    assert "Учебно-образовательный комплекс «ЛукАморье»" in first_table.text
    assert pages[0].blocks[1].text.startswith("УТВЕРЖДАЮ:\nДиректор Департамента")
    assert pages[0].blocks[0].bbox == (74, 39, 891, 55)
    assert pages[0].blocks[11].text == "1/15"
    # `title<LEVEL1>` / `title<LEVEL2>` are real output, not a hypothetical.
    assert pages[0].blocks[3].text == "Акт обследования аварийных деревьев № 1/26"


# E1 page 3 — a picture page with a caption.
def test_page_with_image_caption() -> None:
    pages = parser.parse_pages(_raw("ecology_akt_1_26_p3.txt"))

    assert len(pages) == 1
    caption = pages[0].blocks[1]
    assert caption.type == "caption"
    assert caption.text.startswith("Приложение №1 к акту обследования")
    assert pages[0].blocks[2].type == "figure"
    assert pages[0].blocks[2].text == ""


# `education__spbu-ru__prilozhenie_no_1-7_k_licenzii`, page 4 — text, one equation.
def test_page_with_equation() -> None:
    pages = parser.parse_pages(_raw("spbu_prilozhenie_p4.txt"))

    assert len(pages) == 1
    assert len(pages[0].blocks) == 38
    equation = [block for block in pages[0].blocks if block.type == "formula"]
    assert len(equation) == 1
    assert equation[0].text == "$$\nдом 7-9-11, литера СО;\n$$"


def test_multiple_pages_are_numbered_from_first_index() -> None:
    text = "<PAGE><BLOCK>text[0,0,10,10]<FORK>a<PAGE><BLOCK>text[0,0,10,10]<FORK>b"

    pages = parser.parse_pages(text, first_index=7)

    assert [page.index for page in pages] == [7, 8]
    assert [page.blocks[0].text for page in pages] == ["a", "b"]


def test_trailing_newline_is_trimmed() -> None:
    pages = parser.parse_pages("<PAGE><BLOCK>text[0,0,10,10]<FORK>a\n")

    assert pages[0].blocks[0].text == "a"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty"),
        pytest.param("no markers at all", id="garbage"),
        pytest.param("<BLOCK>text[0,0,10,10]<FORK>a", id="no-page-marker"),
        pytest.param("<PAGE><BLOCK>text[0,0,10,10]a", id="no-fork-marker"),
        pytest.param(
            "<PAGE><BLOCK>text[0,0,10,10]<FORK>a<BLOCK>text[1,1,2,2]", id="block-without-fork"
        ),
        pytest.param("<PAGE><BLOCK>text[0,0,10,10}<FORK>a", id="broken-bracket"),
        pytest.param("<PAGE><BLOCK>[0,0,10,10]<FORK>a", id="no-type"),
        pytest.param("<PAGE><block>text[0,0,10,10]<FORK>a", id="lowercase-marker"),
        pytest.param("<PAGE><BLOCK>text[0,0,10,10]<FORK>a<FORK>b", id="duplicated-fork"),
    ],
)
def test_malformed_output_raises(text: str) -> None:
    with pytest.raises(ParseError):
        parser.parse_pages(text)


def test_truncated_response_is_not_silently_dropped() -> None:
    """A cut-off response must fail loudly: a partial document looks like a full one."""
    text = "<PAGE><BLOCK>text[0,0,10,10]<FORK>a<PAGE><BLOCK>text[0,0,10,10]"

    with pytest.raises(ParseError):
        parser.parse_pages(text)


@pytest.mark.parametrize(
    ("box", "expected"),
    [
        pytest.param("92. 303, 952, 339", (92, 303, 952, 339), id="dot-as-separator"),
        pytest.param("138,, 661, 927, 792", (138, 661, 927, 792), id="empty-field"),
        pytest.param("0,0,10,10", (0, 0, 10, 10), id="clean"),
        pytest.param("93-274, 275, 309", None, id="merged-numbers"),
        pytest.param("0,0,10", None, id="three-numbers"),
        pytest.param("0,0,10,10,20", None, id="five-numbers"),
        pytest.param("-1,0,10,10", None, id="negative"),
        pytest.param("10,10,10,20", None, id="zero-width"),
        pytest.param("0,20,10,10", None, id="inverted"),
        pytest.param("", None, id="empty"),
    ],
)
def test_malformed_box_costs_the_box_not_the_block(box: str, expected: object) -> None:
    """Geometry is optional in the IR: the text must survive a broken coordinate."""
    pages = parser.parse_pages(f"<PAGE><BLOCK>text[{box}]<FORK>аренда")

    assert pages[0].blocks[0].text == "аренда"
    assert pages[0].blocks[0].bbox == expected


def test_control_tokens_are_not_part_of_the_text() -> None:
    """The server runs with `skip_special_tokens=false`, so the tail carries one."""
    text = "<PAGE><BLOCK>page_number[0,0,10,10]<FORK>1/15<\uff5cend\u2581of\u2581sentence\uff5c>"

    pages = parser.parse_pages(text)

    assert pages[0].blocks[0].text == "1/15"


def test_unknown_type_maps_to_other() -> None:
    pages = parser.parse_pages("<PAGE><BLOCK>stamp[0,0,10,10]<FORK>x")

    assert pages[0].blocks[0].type == "other"


def test_markerless_single_page_is_accepted_when_allowed() -> None:
    """llama.cpp strips the special <PAGE> token; one page must still parse."""
    text = "<BLOCK>text[0,0,10,10]<FORK>аренда<BLOCK>title[0,10,10,20]<FORK>договор"

    pages = parser.parse_pages(text, allow_missing_marker=True)

    assert len(pages) == 1
    assert [block.text for block in pages[0].blocks] == ["аренда", "договор"]


def test_markerless_response_is_rejected_by_default() -> None:
    with pytest.raises(ParseError):
        parser.parse_pages("<BLOCK>text[0,0,10,10]<FORK>а")
