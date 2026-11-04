"""Layout mode: typed blocks, reading order, tables and the line-mode fallback."""

from __future__ import annotations

import pytest
from ocrrag_core import OcrFailed, RawDoc
from ocrrag_core.conformance import check_ocr
from ocrrag_core.ports import PluginDeps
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
    await engine.setup(_settings(**overrides), PluginDeps())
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
        reply=[
            Line("АКТ", (10, 5, 100, 15)),
            Line("Заголовок", (10, 35, 200, 50)),
            Line("Первая строка", (10, 75, 200, 90)),
            Line("вторая строка", (10, 95, 200, 110)),
            Line("ячейка", (10, 180, 80, 195)),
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
    # One page-wide detection pass, one table crop: layout does not re-run the detector.
    assert len(recognizer.calls) == 1
    assert len(tables.calls) == 1
    assert doc.attrs["layout"] == "PP-DocLayoutV3"
    assert doc.attrs["tables"] == "SLANet"

    table = page.blocks[3]
    assert table.tables[0].rows[0].cells[0].text == "ячейка"


async def test_table_markup_is_parsed_into_structured_cells() -> None:
    # The engine declares `tables=True`, so it owns the HTML -> TableData conversion:
    # consumers must never have to parse `<table>` out of `Block.text` themselves.
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(
        reply=[
            Line("Наименование", (0, 10, 100, 30)),
            Line("Количество", (120, 10, 200, 30)),
            Line("Яблоки", (0, 40, 100, 60)),
            Line("1", (120, 40, 140, 60)),
            Line("2", (120, 70, 140, 90)),
        ]
    )
    tables = FakeTableParser(
        reply=(
            "<table><tr><th>Наименование</th><th>Количество</th></tr>"
            '<tr><td rowspan="2">Яблоки</td><td>1</td></tr>'
            "<tr><td>2</td></tr></table>"
        )
    )
    engine = await _engine(recognizer, layout, tables)

    block = (await engine.to_document(_pdf())).pages[0].blocks[0]

    assert block.type == "table"
    assert block.text.startswith("<table>"), "markup stays for debugging"
    assert len(block.tables) == 1
    table = block.tables[0]
    assert [[cell.text for cell in row.cells] for row in table.rows] == [
        ["Наименование", "Количество"],
        ["Яблоки", "1"],
        ["2"],
    ]
    assert table.rows[1].cells[0].rowspan == 2
    assert table.rows[0].cells[0].header is True
    assert table.rows[1].cells[0].header is False


async def test_consecutive_lines_of_one_region_become_one_block() -> None:
    layout = FakeLayout(regions=[Region(kind="text", bbox=(0, 0, 300, 100))])
    recognizer = FakeRecognizer(
        reply=[Line("первая", (0, 10, 200, 30)), Line("вторая", (0, 35, 200, 55))]
    )
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert len(page.blocks) == 1
    assert page.blocks[0].text == "первая\nвторая"


async def test_interleaved_regions_are_not_reordered() -> None:
    # Two signature columns: the detector reads line by line across the page, the layout
    # model knows the left and right blocks. Merging the region would pull every right
    # line out of place, so a change of owner starts a new block.
    layout = FakeLayout(
        regions=[
            Region(kind="text", bbox=(0, 0, 100, 100)),
            Region(kind="text", bbox=(200, 0, 300, 100)),
        ]
    )
    recognizer = FakeRecognizer(
        reply=[
            Line("лево 1", (0, 10, 90, 20)),
            Line("право 1", (200, 12, 290, 22)),
            Line("лево 2", (0, 40, 90, 50)),
            Line("право 2", (200, 42, 290, 52)),
        ]
    )
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert [block.text for block in page.blocks] == ["лево 1", "право 1", "лево 2", "право 2"]


async def test_line_outside_every_region_is_still_kept() -> None:
    layout = FakeLayout(regions=[Region(kind="text", bbox=(0, 0, 100, 50))])
    recognizer = FakeRecognizer(
        reply=[Line("абзац", (0, 10, 80, 20)), Line("Страница 1 из 217", (0, 560, 300, 580))]
    )
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    # The model drew no box around the page number: it stays where the detector put it and
    # keeps a plain type instead of being pulled into the paragraph above.
    assert [block.text for block in page.blocks] == ["абзац", "Страница 1 из 217"]
    assert [block.type for block in page.blocks] == ["text", "text"]


async def test_digit_cells_of_one_row_stay_in_column_order() -> None:
    layout = FakeLayout(regions=[Region(kind="text", bbox=(0, 0, 200, 100))])
    recognizer = FakeRecognizer(
        reply=[
            Line("1", (0, 10, 10, 24)),
            Line("2", (20, 12, 30, 26)),
            Line("3", (40, 9, 50, 23)),
        ]
    )
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].text == "1\n2\n3"


async def test_hyphenated_lines_become_one_word() -> None:
    layout = FakeLayout(regions=[Region(kind="text", bbox=(0, 0, 200, 100))])
    recognizer = FakeRecognizer(reply=[Line("кото-", (0, 0, 80, 20)), Line("рый", (0, 25, 60, 45))])
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].text == "который"


async def test_low_confidence_region_keeps_text_but_loses_its_type() -> None:
    layout = FakeLayout(
        regions=[
            Region(kind="header", bbox=(0, 0, 100, 50), confidence=0.2),
            Region(kind="text", bbox=(0, 60, 100, 110), confidence=0.9),
        ]
    )
    recognizer = FakeRecognizer(
        reply=[Line("может быть шапка", (0, 0, 90, 20)), Line("живой", (0, 60, 80, 80))]
    )
    engine = await _engine(recognizer, layout, layout_score_threshold=0.5)

    page = (await engine.to_document(_pdf())).pages[0]

    assert [block.type for block in page.blocks] == ["text", "text"]
    assert page.blocks[0].text == "может быть шапка"


async def test_figure_with_recognised_text_keeps_the_evidence() -> None:
    layout = FakeLayout(regions=[Region(kind="image", bbox=(0, 0, 200, 100))])
    recognizer = FakeRecognizer(reply=[Line("7 7 4 4 0 0 1 4 9 7", (0, 10, 180, 30))])
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].type == "figure"
    assert page.blocks[0].text == "7 7 4 4 0 0 1 4 9 7"


async def test_formula_is_not_read_by_the_cyrillic_recogniser() -> None:
    layout = FakeLayout(regions=[Region(kind="display_formula", bbox=(0, 0, 200, 80))])
    recognizer = FakeRecognizer(reply=[Line("x = 2", (0, 10, 100, 30))])
    engine = await _engine(recognizer, layout)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].type == "formula"
    assert page.blocks[0].text == ""


async def test_table_parser_failure_falls_back_to_text() -> None:
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(reply=[Line("ячейка", (0, 10, 80, 30))])
    tables = FakeTableParser(error=OcrFailed("structure model failed"))
    engine = await _engine(recognizer, layout, tables)

    page = (await engine.to_document(_pdf())).pages[0]

    assert [block.type for block in page.blocks] == ["table"]
    assert page.blocks[0].text == "ячейка"
    assert len(tables.calls) == 1
    assert len(recognizer.calls) == 1


async def test_table_markup_that_drops_lines_falls_back_to_text() -> None:
    # The crop-based cell detector regularly loses rows the page detector read; structure
    # must not cost text, so a partial table is emitted as lines instead of markup.
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(
        reply=[
            Line("Наименование показателя", (0, 10, 200, 30)),
            Line("Сведения о гражданстве", (0, 40, 200, 60)),
        ]
    )
    tables = FakeTableParser(reply="<table><tr><td>Наименование показателя</td></tr></table>")
    engine = await _engine(recognizer, layout, tables)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].type == "table"
    assert page.blocks[0].text == "Наименование показателя\nСведения о гражданстве"


async def test_table_markup_that_reorders_cells_falls_back_to_text() -> None:
    # The layout model calls a page of prose a table; the crop parser then fills rows
    # column by column and the whole page is shuffled. Same words, wrong order, so the
    # lines win.
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(
        reply=[
            Line("левая колонка", (0, 10, 120, 30)),
            Line("правая колонка", (130, 10, 250, 30)),
            Line("вторая строка", (0, 40, 250, 60)),
        ]
    )
    tables = FakeTableParser(
        reply=(
            "<table><tr><td>левая колонка</td></tr>"
            "<tr><td>вторая строка</td></tr>"
            "<tr><td>правая колонка</td></tr></table>"
        )
    )
    engine = await _engine(recognizer, layout, tables)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].type == "table"
    assert page.blocks[0].text == "левая колонка\nправая колонка\nвторая строка"


async def test_table_markup_that_duplicates_cells_falls_back_to_text() -> None:
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(reply=[Line("итого 37500.00", (0, 10, 200, 30))])
    tables = FakeTableParser(
        reply=('<table><tr><td rowspan="2">итого 37500.00</td><td>итого 37500.00</td></tr></table>')
    )
    engine = await _engine(recognizer, layout, tables)

    page = (await engine.to_document(_pdf())).pages[0]

    assert page.blocks[0].type == "table"
    assert page.blocks[0].text == "итого 37500.00"


async def test_unparsed_table_is_still_read_as_text() -> None:
    layout = FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 250, 200))])
    recognizer = FakeRecognizer(reply=[Line("ячейка", (0, 10, 80, 30))])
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
    engine = await _engine(
        FakeRecognizer(reply=[Line("ячейка", (10, 20, 100, 40))]),
        FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 300, 400))]),
        FakeTableParser(),
    )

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
