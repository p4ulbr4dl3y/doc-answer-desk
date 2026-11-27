"""The doubt report on the server: same rule the web computed, now one implementation."""

from __future__ import annotations

from ocrrag_core import Block, Page
from ocrrag_lib_layout import (
    DOUBT_NOTE,
    DOUBT_ORDER,
    doubt_words,
    doubts_of,
    page_doubts,
)

SIZE = 1000


def _block(*, bbox: tuple[float, float, float, float] | None = None, **kwargs: object) -> Block:
    data = {"id": "b", "type": "text", "text": "строка"}
    data.update(kwargs)  # type: ignore[arg-type]
    return Block(
        **data,  # type: ignore[arg-type]
        bbox=None if bbox is None else {"x0": bbox[0], "y0": bbox[1], "x1": bbox[2], "y1": bbox[3]},
    )


def _rows(count: int, *, start: int = 0) -> list[Block]:
    """Lines stacked with gaps: a page whose rows the cut can separate."""
    return [
        _block(
            id=f"r{start + index}",
            bbox=(100, 100 + index * 120, 900, 160 + index * 120),
        )
        for index in range(count)
    ]


def _page(blocks: list[Block], index: int = 0) -> Page:
    return Page(index=index, width=SIZE, height=SIZE, blocks=tuple(blocks))


def test_says_nothing_about_a_page_the_cut_can_read() -> None:
    columns = _page(
        [
            _block(id="a", bbox=(100, 100, 480, 300), text="левая колонка"),
            _block(id="b", bbox=(520, 100, 900, 300), text="правая колонка"),
            _block(id="c", bbox=(100, 320, 480, 520), text="и ещё"),
        ]
    )

    assert page_doubts(columns) == ()


def test_flags_a_page_whose_banner_closes_every_band() -> None:
    """Two columns plus one picture over the gutter: a y-sort would read across them."""
    mixed = _page(
        [
            _block(id="1", bbox=(100, 100, 480, 300)),
            _block(id="2", bbox=(520, 120, 900, 320)),
            _block(id="3", bbox=(100, 340, 480, 540)),
            _block(id="4", bbox=(520, 360, 900, 560)),
            _block(id="5", bbox=(100, 250, 900, 360), type="figure", text=""),
        ]
    )

    assert page_doubts(mixed) == ("order",)


def test_leaves_a_dense_single_column_alone() -> None:
    """No band, and nothing to mix: flagging this page is the noise the report avoids."""
    dense = _page(
        [
            _block(id=f"d{index}", bbox=(100, 100 + index * 190, 900, 260 + index * 190))
            for index in range(4)
        ]
    )

    assert page_doubts(dense) == ()


def test_leaves_a_sparse_page_alone_with_two_lines_no_order_can_be_wrong() -> None:
    sparse = _page(
        [
            _block(id="t", bbox=(100, 100, 900, 200), type="title", text="Акт"),
            _block(id="b", bbox=(100, 300, 900, 400)),
        ]
    )

    assert page_doubts(sparse) == ()


def test_flags_a_boilerplate_block_that_carries_a_sentence() -> None:
    sentence = _block(
        id="h",
        type="header",
        text=(
            "Федеральное государственное автономное образовательное учреждение высшего "
            "образования, его филиалы и представительства в субъектах Российской Федерации"
        ),
        bbox=(100, 20, 900, 80),
    )

    assert page_doubts(_page([sentence, *_rows(3)])) == ("text",)


def test_accepts_a_running_head_of_a_few_words() -> None:
    running = _block(id="h", type="header", text="Приказ № 42 от 3 марта", bbox=(100, 20, 900, 80))

    assert page_doubts(_page([running, *_rows(3)])) == ()


def test_flags_a_block_without_coordinates_its_page_has_no_geometry() -> None:
    assert page_doubts(_page([_block(id="x", bbox=None), *_rows(3)])) == ("boxes",)


def test_leaves_a_digital_page_without_any_coordinates_alone() -> None:
    """A .docx has no boxes on any block: consistent, nothing to mark up with, no doubt."""
    digital = _page([_block(id=f"d{index}", bbox=None) for index in range(4)])

    assert page_doubts(digital) == ()


def test_flags_an_empty_page_before_anything_else() -> None:
    assert page_doubts(_page([])) == ("empty",)


def test_puts_the_worst_reason_first() -> None:
    sentence = _block(id="f", type="footer", text="x" * 200, bbox=None)
    mixed = _page(
        [
            sentence,
            _block(id="a", bbox=(100, 100, 480, 300)),
            _block(id="b", bbox=(520, 100, 900, 300)),
        ]
    )

    assert page_doubts(mixed) == ("text", "boxes")


def test_a_page_without_page_size_has_no_geometry_to_judge() -> None:
    """Zero width/height is not a small page: a citation can carry blocks and no size."""
    page = Page(index=0, blocks=tuple(_rows(4)))

    assert page_doubts(page) == ("boxes",)


def test_lists_only_the_pages_with_a_reason_worst_first() -> None:
    clean = _page(_rows(2), 0)
    empty = _page([], 1)
    missing = _page([_block(id="x", bbox=None), *_rows(3)], 2)
    text = _page(
        [_block(id="h", type="header", text="y" * 130, bbox=(100, 20, 900, 80)), *_rows(3)], 3
    )

    found = doubts_of([clean, empty, missing, text])

    assert [(review.index, review.reasons) for review in found] == [
        (1, ("empty",)),
        (3, ("text",)),
        (2, ("boxes",)),
    ]
    assert doubt_words(found[1].reasons) == "текст"


def test_words_read_in_the_order_the_report_uses_not_the_order_asked() -> None:
    assert doubt_words(("boxes", "order")) == "порядок · рамки"


def test_has_one_sentence_per_reason() -> None:
    assert sorted(DOUBT_NOTE) == sorted(DOUBT_ORDER)
    assert len(set(DOUBT_NOTE.values())) == len(DOUBT_ORDER)


def test_a_clean_document_reports_nothing() -> None:
    assert doubts_of([_page(_rows(4), 0), _page(_rows(4, start=4), 1)]) == ()
