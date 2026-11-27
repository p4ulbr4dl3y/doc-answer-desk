"""Parser against pages the real checkpoint produced (see `fixtures/` for provenance)."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_lib_uocr_format import parser
from ocrrag_lib_uocr_format.parser import ParseError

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
def test_strict_mode_refuses_malformed_output(text: str) -> None:
    """`strict_parse` is the pre-tolerance rule: one bad counter, no page."""
    with pytest.raises(ParseError):
        parser.parse_pages(text, tolerant=False)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "<PAGE><BLOCK>text[0,0,10,10]<FORK>a<FORK>b", "a\nb", id="stray-fork-is-a-break"
        ),
        pytest.param("<PAGE><BLOCK>text[0,0,10,10]a", "a", id="header-without-fork"),
        pytest.param("<PAGE><BLOCK>[0,0,10,10]<FORK>a", "a", id="header-without-type"),
    ],
)
def test_recoverable_damage_keeps_its_text(text: str, expected: str) -> None:
    pages = parser.parse_pages(text)

    assert len(pages) == 1
    assert [block.text for block in pages[0].blocks] == [expected]


def test_a_cut_off_block_is_counted_not_silently_dropped() -> None:
    """The header was cut before its box: no text to keep, but the readable block survives."""
    text = "<PAGE><BLOCK>text[0,0,10,10]<FORK>a<BLOCK>text[0,0,10,"

    pages = parser.parse_pages(text)

    assert [block.text for block in pages[0].blocks] == ["a"]
    assert pages[0].dropped == 1
    assert pages[0].recovered == 0


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("<PAGE><BLOCK>text[0,0,10,", id="nothing-but-a-cut-header"),
        pytest.param("<PAGE><BLOCK>text[0,0,10,10}<FORK>a", id="broken-bracket"),
    ],
)
def test_a_page_with_nothing_readable_is_still_an_error(text: str) -> None:
    """Tolerance is about keeping content, not about inventing pages from garbage."""
    with pytest.raises(ParseError):
        parser.parse_pages(text)


def test_single_page_response_ignores_a_repeated_page_marker() -> None:
    """One request is one page: a `<PAGE>` repeated mid-page must not shift the next index."""
    text = "<BLOCK>text[0,0,10,10]<FORK>a<PAGE><BLOCK>text[0,0,10,10]<FORK>b"

    pages = parser.parse_pages(text, first_index=4, allow_missing_marker=True)

    assert [page.index for page in pages] == [4]
    assert [block.text for block in pages[0].blocks] == ["a", "b"]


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
    assert pages[0].blocks[0].text == "x"
    assert pages[0].unknown_labels == 1


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        pytest.param("text", "text", id="text"),
        pytest.param("aside_text", "text", id="aside-text"),
        pytest.param("ref_text", "text", id="ref-text"),
        pytest.param("algorithm", "text", id="algorithm"),
        pytest.param("title", "title", id="title"),
        pytest.param("header", "header", id="header"),
        pytest.param("footer", "footer", id="footer"),
        pytest.param("page_number", "page_number", id="page-number"),
        pytest.param("page_footnote", "footnote", id="page-footnote"),
        pytest.param("page_foot", "footnote", id="page-foot"),
        pytest.param("image_footnote", "footnote", id="image-footnote"),
        pytest.param("table_footnote", "footnote", id="table-footnote"),
        pytest.param("image", "figure", id="image"),
        pytest.param("figure", "figure", id="figure"),
        pytest.param("picture", "figure", id="picture"),
        pytest.param("chart", "figure", id="chart"),
        pytest.param("img", "figure", id="img"),
        pytest.param("seal", "figure", id="seal"),
        pytest.param("image_caption", "caption", id="image-caption"),
        pytest.param("figure_caption", "caption", id="figure-caption"),
        pytest.param("table_caption", "caption", id="table-caption"),
        pytest.param("table", "table", id="table"),
        pytest.param("equation", "formula", id="equation"),
        pytest.param("formula", "formula", id="formula"),
        pytest.param("list", "list", id="list"),
        pytest.param("other", "other", id="other"),
        pytest.param("cross_text", "text", id="cross-text"),
        pytest.param("append_table", "table", id="append-table"),
        pytest.param("cross_chart", "figure", id="cross-chart"),
    ],
)
def test_every_checkpoint_label_has_an_ir_type(label: str, expected: str) -> None:
    """A label the checkpoint emits must not disappear into `other` without a trace."""
    pages = parser.parse_pages(f"<PAGE><BLOCK>{label}[0,0,10,10]<FORK>x")

    assert pages[0].blocks[0].type == expected
    assert pages[0].unknown_labels == 0


def test_an_unknown_label_in_a_recovered_page_is_counted() -> None:
    text = "<PAGE><BLOCK>stamp[0,0,10,10]<FORK>первая<FORK>вторая"

    pages = parser.parse_pages(text)

    assert pages[0].blocks[0].text == "первая\nвторая"
    assert pages[0].blocks[0].type == "other"
    assert pages[0].unknown_labels == 1
    assert pages[0].extra_forks == 1


def test_markerless_single_page_is_accepted_when_allowed() -> None:
    """llama.cpp strips the special <PAGE> token; one page must still parse."""
    text = "<BLOCK>text[0,0,10,10]<FORK>аренда<BLOCK>title[0,10,10,20]<FORK>договор"

    pages = parser.parse_pages(text, allow_missing_marker=True)

    assert len(pages) == 1
    assert [block.text for block in pages[0].blocks] == ["аренда", "договор"]


def test_markerless_response_is_rejected_by_default() -> None:
    with pytest.raises(ParseError):
        parser.parse_pages("<BLOCK>text[0,0,10,10]<FORK>а")


# Real malformed pages from the reference corpus (full model output, one page per file).
# They are the reason the tolerant pass exists: strict parsing dropped each of them whole.
# Provenance: `~/work/corpus/distill-ocr/pages`, `uocr2-q4km-ru-20261028`.


def test_a_stray_fork_costs_a_line_break_not_the_page() -> None:
    # ecology__mnr-gov-ru__2026-04-006189c2, page 9: one table, 1987 chars, one extra <FORK>.
    pages = parser.parse_pages(_raw("uocr2_stray_fork_p9.txt"), allow_missing_marker=True)

    page = pages[0]
    assert [block.type for block in page.blocks] == ["table", "page_number"]
    assert page.blocks[0].text.startswith("<table><tr><th>1</th><th>2</th>")
    assert page.blocks[1].text == "9"
    assert page.extra_forks == 1
    assert page.dropped == 0


def test_nested_and_forkless_headers_keep_every_readable_block() -> None:
    # education__spbu-ru__licenziya-391b6202, page 1: the model restarts the page mid-stream,
    # writes `image[...]table[...]<FORK>` twice and repeats boxes without a <FORK>.
    pages = parser.parse_pages(_raw("uocr2_nested_headers_p1.txt"), allow_missing_marker=True)

    page = pages[0]
    text = "\n".join(block.text for block in page.blocks)
    assert len(page.blocks) + page.dropped == 83  # every <BLOCK> accounts for one outcome
    assert page.dropped == 9  # all nine are headers cut before their box
    assert page.recovered == 8
    assert "ЛИЦЕНЗИЯ" in text
    assert text.count("<table><tr><td>№</td><td>2063") == 2  # both nested tables survived


def test_a_repeated_page_marker_inside_one_request_stays_one_page() -> None:
    # finance__data-nalog-ru__10m_23-ae505f92, page 4: two <PAGE> markers for one page.
    raw = _raw("uocr2_repeated_page_marker_p4.txt")
    assert raw.count("<PAGE>") == 2

    pages = parser.parse_pages(raw, first_index=3, allow_missing_marker=True)

    assert [page.index for page in pages] == [3]
    text = "\n".join(block.text for block in pages[0].blocks)
    assert "АДМИНИСТРАТОРЫ ДОХОДОВ ЗА 9 МЕСЯЦЕВ" in text
    assert "ЯНВ" in text


def test_a_fork_inside_a_table_is_not_dropped() -> None:
    # finance__data-nalog-ru__infplan17_1819-d04ed63a, page 7: one 9410-char table.
    page = parser.parse_pages(_raw("uocr2_table_with_fork_p7.txt"), allow_missing_marker=True)[0]

    assert len(page.blocks) == 1
    assert page.blocks[0].type == "table"
    assert len(page.blocks[0].text) > 9_000
    assert "<FORK>" not in page.blocks[0].text
    assert page.extra_forks == 1


def test_a_cut_header_mid_page_keeps_the_rest_of_the_page() -> None:
    # sport__...__FZ_o_fizkulture_i_sporte, page 52: one header is cut after `text[138,`.
    page = parser.parse_pages(_raw("uocr2_cut_header_p52.txt"), allow_missing_marker=True)[0]

    text = "\n".join(block.text for block in page.blocks)
    assert page.dropped == 1
    assert "Статья 20.4. Привлечение иностранных" in text
    assert "text[138," not in text


@pytest.mark.parametrize(
    "name",
    [
        "uocr2_stray_fork_p9.txt",
        "uocr2_nested_headers_p1.txt",
        "uocr2_repeated_page_marker_p4.txt",
        "uocr2_table_with_fork_p7.txt",
        "uocr2_cut_header_p52.txt",
    ],
)
def test_strict_mode_still_fails_on_the_five_real_pages(name: str) -> None:
    with pytest.raises(ParseError):
        parser.parse_pages(_raw(name), allow_missing_marker=True, tolerant=False)


@pytest.mark.parametrize(
    "name",
    ["ecology_akt_1_26_p1.txt", "ecology_akt_1_26_p3.txt", "spbu_prilozhenie_p4.txt"],
)
def test_healthy_pages_are_untouched_by_the_tolerant_pass(name: str) -> None:
    """The strict result is the normal path: no recovery may change a page that parses."""
    strict = parser.parse_pages(_raw(name), tolerant=False)
    tolerant = parser.parse_pages(_raw(name))

    assert tolerant == strict
    assert all(page.recovered == page.dropped == page.extra_forks == 0 for page in tolerant)
    assert all(page.unknown_labels == 0 for page in tolerant)
