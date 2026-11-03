"""Layout mode: typed blocks, reading order, tables and the line-mode fallback."""

from __future__ import annotations

import pytest
from ocrrag_core import OcrFailed, RawDoc, attach_tables
from ocrrag_core.conformance import check_ocr
from ocrrag_plugin_ocr_paddle import Line, PaddleOcr, PaddleSettings, Region
from paddle_fakes import (
    LINE_TEXT,
    TABLE_HTML,
    FakeLayout,
    FakeRecognizer,
    FakeTableParser,
    pdf_bytes,
    png_bytes,
)
from pydantic import ValidationError


def _settings(**overrides: object) -> PaddleSettings:
    return PaddleSettings.model_validate({"dpi": 72, "max_side": 600} | overrides)


def _pdf(pages: int = 1) -> RawDoc:
    return RawDoc(uri="акт.pdf", data=pdf_bytes(pages), media_type="application/pdf")


async def _engine(
    recognizer: FakeRecognizer,
    analyzer: FakeLayout | None = None,
    table_parser: FakeTableParser | None = None,
    **overrides: object,
) -> PaddleOcr:
    engine = PaddleOcr(recognizer=recognizer, layout=analyzer, tables=table_parser)
    await engine.setup(_settings(**overrides), {})
    return engine


async def test_layout_emits_typed_blocks_in_reading_order() -> None:
    layout = FakeLayout(
        regions=[
            Region(kind="header", bbox=(0, 0, 300, 20)),
            Region(kind="doc_title", bbox=(0, 30, 300, 60)),
            Region(kind="text", bbox=(0, 70, 300, 150)),
            Region(kind="table", bbox=(0, 170, 300, 270)),
            Region(kind="image", bbox=(0, 280, 300, 380)),
        ]
    )
    recognizer = FakeRecognizer(
        replies=[
            [Line("АКТ", (10, 5, 100, 15))],
            [Line("Заголовок", (10, 5, 200, 20))],
            [Line("Первая строка", (10, 5, 200, 20)), Line("вторая строка", (10, 25, 200, 40))],
        ]
    )
    tables = FakeTableParser()
    engine = await _engine(recognizer, layout, tables)

    doc = await engine.to_document(_pdf())
    page = doc.pages[0]

    assert page.ordered is True
    assert [block.type for block in page.blocks] == [
        "header",
        "title",
        "text",
        "table",
        "figure",
    ]
    assert [block.text for block in page.blocks] == [
        "АКТ",
        "Заголовок",
        "Первая строка\nвторая строка",
        TABLE_HTML,
        "",
    ]
    assert len(recognizer.calls) == 3  # table and figure do not go through rec
    assert len(tables.calls) == 1
    assert doc.attrs["layout"] == "PP-DocLayoutV3"
    assert doc.attrs["tables"] == "SLANet"

    attached = attach_tables(doc)
    table = attached.pages[0].blocks[3]
    assert table.tables[0].rows[0].cells[0].text == "ячейка"


async def test_reading_order_is_model_order_not_emission_order() -> None:
    layout = FakeLayout(
        regions=[
            Region(kind="text", bbox=(0, 0, 100, 50), order=1),
            Region(kind="text", bbox=(0, 60, 100, 110), order=0),
        ]
    )
    recognizer = FakeRecognizer(
        replies=[
            [Line("первый", (0, 0, 80, 20))],
            [Line("второй", (0, 0, 80, 20))],
        ]
    )
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert [block.text for block in page.blocks] == ["первый", "второй"]


async def test_hyphenated_lines_become_one_word() -> None:
    layout = FakeLayout(regions=[Region(kind="text", bbox=(0, 0, 200, 100))])
    recognizer = FakeRecognizer(reply=[Line("кото-", (0, 0, 80, 20)), Line("рый", (0, 25, 60, 45))])
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].text == "который"


async def test_low_confidence_region_is_dropped() -> None:
    layout = FakeLayout(
        regions=[
            Region(kind="text", bbox=(0, 0, 100, 50), confidence=0.2),
            Region(kind="text", bbox=(0, 60, 100, 110), confidence=0.9),
        ]
    )
    recognizer = FakeRecognizer(reply=[Line("живой", (0, 0, 80, 20))])
    engine = await _engine(recognizer, layout, layout_score_threshold=0.5)

    page = (await engine.to_document(_pdf())).pages[0]

    assert [block.text for block in page.blocks] == ["живой"]


async def test_table_parser_failure_falls_back_to_text() -> None:
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(reply=[Line("ячейка", (0, 0, 80, 20))])
    tables = FakeTableParser(error=OcrFailed("structure model failed"))
    engine = await _engine(recognizer, layout, tables)

    page = (await engine.to_document(_pdf())).pages[0]

    assert [block.type for block in page.blocks] == ["table"]
    assert page.blocks[0].text == "ячейка"
    assert len(tables.calls) == 1
    assert len(recognizer.calls) == 1


async def test_unparsed_table_is_still_read_as_text() -> None:
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(reply=[Line("ячейка", (0, 0, 80, 20))])
    tables = FakeTableParser(reply=None)
    engine = await _engine(recognizer, layout, tables)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].type == "table"
    assert page.blocks[0].text == "ячейка"


async def test_layout_failure_falls_back_to_line_mode() -> None:
    layout = FakeLayout(error=OcrFailed("layout model failed"))
    recognizer = FakeRecognizer()
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.ordered is False
    assert [block.text for block in page.blocks] == [LINE_TEXT]
    assert len(layout.calls) == 1
    assert len(recognizer.calls) == 1


async def test_empty_layout_falls_back_to_line_mode() -> None:
    layout = FakeLayout(regions=[])
    recognizer = FakeRecognizer()
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.ordered is False
    assert [block.text for block in page.blocks] == [LINE_TEXT]


async def test_layout_disabled_keeps_line_mode() -> None:
    layout = FakeLayout(regions=[Region(kind="title", bbox=(0, 0, 200, 50))])
    recognizer = FakeRecognizer()
    engine = await _engine(recognizer, layout, layout=False, tables=False)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.ordered is False
    assert layout.calls == []


async def test_tables_require_layout() -> None:
    with pytest.raises(ValidationError, match="tables=true requires layout=true"):
        PaddleSettings(layout=False, tables=True)


async def test_conformance_ocr_with_layout() -> None:
    engine = await _engine(FakeRecognizer(), FakeLayout(), FakeTableParser())

    await check_ocr(
        engine,
        [
            RawDoc(uri="акт.pdf", data=pdf_bytes(2), media_type="application/pdf"),
            RawDoc(uri="скан.png", data=png_bytes(), media_type="image/png"),
        ],
    )

    await engine.aclose()


async def test_injected_backends_are_not_closed() -> None:
    recognizer = FakeRecognizer()
    layout = FakeLayout()
    tables = FakeTableParser()
    engine = await _engine(recognizer, layout, tables)

    await engine.aclose()

    assert recognizer.closed is False
    assert layout.closed is False
    assert tables.closed is False
