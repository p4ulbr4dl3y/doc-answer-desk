"""Tests for ideal chunker: markup safety, tables, Russian text, dual budget, carryover."""

from __future__ import annotations

import math

import pytest
from ocrrag_core.types import Block, ChunkOptions, Document, Page, TableCell, TableData, TableRow
from ocrrag_plugin_chunker_layout import LayoutChunker, LayoutSettings
from ocrrag_plugin_chunker_layout._counter import _Counter, _load_tokenizer
from ocrrag_plugin_chunker_layout._tables import (
    MARKUP_RE,
    _close_dangling_row,
    _repeated_header,
    _row_key,
    _split_table,
    render_tables_to_html,
)
from ocrrag_plugin_chunker_layout._text import _graphemes, dehyphenate_text, split_sentences


def test_markup_unpaired_less_than():
    """Unpaired '<' in formulas, arrows or broken OCR must never be lost."""
    samples = [
        "Цена < 100 руб.",
        "x < 5 and y > 3",
        "A <- B -> C",
        "Проверка < без закрывающего тега",
        "Формула: a < b < c",
        "Смесь: <b>Жирный</b> текст и x < 10.",
    ]
    for text in samples:
        tokens = MARKUP_RE.findall(text)
        assert "".join(tokens) == text, f"Lost characters in {text!r}"


def test_block_tables_rendering_to_canonical_html():
    """Block.tables (TableData) rendered to canonical HTML when text has no <table>."""
    table = TableData(
        rows=(
            TableRow(cells=(TableCell(text="Заголовок 1", header=True, colspan=2),)),
            TableRow(
                cells=(
                    TableCell(text="Ячейка A", rowspan=2),
                    TableCell(text="Ячейка B"),
                )
            ),
            TableRow(cells=(TableCell(text="Ячейка C"),)),
        )
    )
    html = render_tables_to_html([table])
    assert "<table>" in html
    assert '<thead><tr><th colspan="2">Заголовок 1</th></tr></thead>' in html
    assert "<tbody>" in html
    assert '<td rowspan="2">Ячейка A</td>' in html
    assert "<td>Ячейка B</td>" in html
    assert "<td>Ячейка C</td>" in html
    assert "</tbody></table>" in html


@pytest.mark.asyncio
async def test_chunker_renders_block_tables():
    """LayoutChunker automatically renders Block.tables when block.text has no table markup."""
    table = TableData(
        rows=(
            TableRow(
                cells=(
                    TableCell(text="Колонка 1", header=True),
                    TableCell(text="Колонка 2", header=True),
                )
            ),
            TableRow(cells=(TableCell(text="100"), TableCell(text="200"))),
        )
    )
    doc = Document(
        id="doc-tables",
        source="test",
        content_hash="h1",
        pages=(
            Page(
                index=0,
                blocks=(Block(id="b0", type="table", text="", tables=(table,)),),
            ),
        ),
    )
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(chars_per_token=4.0), {})
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=800))
    assert len(chunks) == 1
    assert "<table><thead><tr><th>Колонка 1</th><th>Колонка 2</th></tr></thead>" in chunks[0].text
    assert "<tbody><tr><td>100</td><td>200</td></tr></tbody></table>" in chunks[0].text


def test_row_key_distinguishes_cell_boundaries():
    """Different cell groupings must produce distinct row keys."""
    row1 = "<tr><td>12</td><td>34</td></tr>"
    row2 = "<tr><td>1</td><td>234</td></tr>"
    assert _row_key(row1) != _row_key(row2)

    # But spacing and case inside cells are normalized
    row3 = "<tr> <td> 12 </td> <td> 34 </td> </tr>"
    assert _row_key(row1) == _row_key(row3)


def test_repeated_header_preserves_thead_and_tbody():
    """_repeated_header preserves structural </thead> and <tbody> tags."""
    header = (
        "<table><thead><tr><th>H1</th><th>H2</th></tr></thead>"
        "<tbody><tr><td>D1</td><td>D2</td></tr></tbody></table>"
    )
    cont = (
        "<table><thead><tr><th>H1</th><th>H2</th></tr></thead>"
        "<tbody><tr><td>D3</td><td>D4</td></tr></tbody></table>"
    )

    res = _repeated_header(cont, header)
    assert res is not None
    text, matched = res
    assert matched == 1
    assert "</thead>" in text
    assert "<tbody>" in text
    assert "<tr><td>D3</td><td>D4</td></tr>" in text
    # Ensure body rows are inside tbody, not orphaned in thead
    assert text.index("</thead>") < text.index("<tbody>") < text.index("<td>D3</td>")


def test_split_table_with_caption_and_case_insensitivity():
    """_split_table handles <caption> and uppercase table tags structurally."""
    counter = _Counter(None, 4.0)
    # Uppercase and mixed case tags with caption
    table_text = (
        "<TABLE><CAPTION>Отчет о прибылях</CAPTION>"
        "<THEAD><TR><TH>Год</TH><TH>Прибыль</TH></TR></THEAD>"
        "<TBODY>"
        "<TR><TD>2021</TD><TD>100000000000000000000</TD></TR>"
        "<TR><TD>2022</TD><TD>200000000000000000000</TD></TR>"
        "<TR><TD>2023</TD><TD>300000000000000000000</TD></TR>"
        "<TR><TD>2024</TD><TD>400000000000000000000</TD></TR>"
        "</TBODY></TABLE>"
    )
    # Budget large enough for header+caption+row, but small enough to force split
    parts = _split_table(table_text, budget=50, counter=counter, chars_per_token=4.0)
    assert parts is not None
    assert len(parts) >= 2
    for part in parts:
        assert part.lower().startswith("<table")
        assert part.lower().endswith("</table>")
        assert "<th" in part.lower()  # Header repeated


@pytest.mark.asyncio
async def test_cross_page_header_carryover():
    """Continuation table on page P+1 inherits header from page P when without one."""
    page0_table = (
        "<table><thead><tr><th>Артикул</th><th>Наименование</th><th>Цена</th></tr></thead>"
        "<tbody><tr><td>001</td><td>Товар 1</td><td>100</td></tr></tbody></table>"
    )
    # Continuation table on page 1 has 3 columns but no header (only td rows)
    page1_table = (
        "<table><tbody>"
        "<tr><td>002</td><td>Товар 2</td><td>200</td></tr>"
        "<tr><td>003</td><td>Товар 3</td><td>300</td></tr>"
        "</tbody></table>"
    )
    doc = Document(
        id="doc-carryover",
        source="test",
        content_hash="h1",
        pages=(
            Page(index=0, blocks=(Block(id="p0-b0", type="table", text=page0_table),)),
            Page(index=1, blocks=(Block(id="p1-b0", type="table", text=page1_table),)),
        ),
    )
    chunker = LayoutChunker()
    # High max_tokens so each page is one chunk (separate chunks)
    await chunker.setup(LayoutSettings(chars_per_token=4.0), {})
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=60, overlap=0))
    assert len(chunks) == 2
    # Chunk for page 1 should have received the carried-over header
    assert "<th>Артикул</th>" in chunks[1].text
    assert "<td>002</td>" in chunks[1].text


def test_universal_dehyphenation():
    """Universal dehyphenation merges words broken across newlines without domain dictionaries."""
    text = "Это простой доку-\nмент для проверки.\nВторой при-\nмер текста."
    res = dehyphenate_text(text)
    assert "документ" in res
    assert "пример" in res


def test_universal_sentence_splitting():
    """Sentence splitting does not break on initials, chained abbreviations, or numbers."""
    text = (
        "В 2024 г. был принят закон. Согласно ст. 10 Закона, "
        "размер выплаты составляет 100 тыс. руб. "
        "Академик А. Б. Иванов и др. подтвердили это. Следующее предложение началось здесь! "
        "И еще одно? Да, безусловно."
    )
    sentences = split_sentences(text)
    assert len(sentences) == 6
    assert sentences[0] == "В 2024 г. был принят закон. "
    assert "Согласно ст. 10 Закона" in sentences[1]
    assert "А. Б. Иванов и др. подтвердили это. " in sentences[2]
    assert sentences[3] == "Следующее предложение началось здесь! "
    assert sentences[4] == "И еще одно? "
    assert sentences[5] == "Да, безусловно."


@pytest.mark.asyncio
async def test_merge_short_intermediate_chunk():
    """Short intermediate chunk (< min_tokens) merges with adjacent chunk."""
    doc = Document(
        id="doc-short",
        source="test",
        content_hash="h1",
        pages=(
            Page(
                index=0,
                blocks=(
                    Block(
                        id="b0",
                        type="text",
                        text="Большой начальный блок текста с большим количеством информации.",
                    ),
                    Block(id="b1", type="text", text="Коротко."),
                    Block(
                        id="b2",
                        type="text",
                        text="Завершающий блок информации достаточного объема.",
                    ),
                ),
            ),
        ),
    )
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(chars_per_token=4.0), {})
    # Very small max_tokens so blocks would naturally separate, but min_tokens causes merge
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=50, min_tokens=10, overlap=0))
    # 'Коротко.' (< 10 tokens) should not remain as its own standalone chunk
    for chunk in chunks:
        if "Коротко." in chunk.text:
            assert chunk.text != "Коротко.", "Intermediate short block was not merged"


def test_combining_unicode_characters():
    """Combining Unicode marks (accents, diaeresis) are kept attached to base characters."""
    # Text with combining acute accent U+0301 on 'е'
    accented_text = "сло́во"  # 'о' + combining acute accent
    clusters = _graphemes(accented_text)
    # The combining acute mark must remain attached to 'о'
    assert len(clusters) == 5
    assert clusters[2] == "о́"


def test_close_dangling_row_case_insensitive():
    """Unclosed <TR> in uppercase is closed before </TABLE>."""
    table = "<TABLE><TR><TD>1</TD></TABLE>"
    closed = _close_dangling_row(table)
    assert closed == "<TABLE><TR><TD>1</TD></tr></TABLE>"


@pytest.mark.asyncio
async def test_dual_budget_max_chars():
    """max_chars strictly limits chunk length in characters alongside tokens."""
    long_text = "слово " * 100  # 600 chars, ~100 tokens
    doc = Document(
        id="doc-chars",
        source="test",
        content_hash="h1",
        pages=(Page(index=0, blocks=(Block(id="b0", type="text", text=long_text),)),),
    )
    chunker = LayoutChunker()
    # Token budget is huge (1000), but max_chars is tight (150)
    await chunker.setup(LayoutSettings(max_chars=150, chars_per_token=4.0), {})
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=1000))
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk.text) <= 150, f"Chunk exceeded max_chars: {len(chunk.text)}"


@pytest.mark.asyncio
async def test_respect_layout_false():
    """When respect_layout is False, blocks retain original document emission order."""
    doc = Document(
        id="doc-order",
        source="test",
        content_hash="h1",
        pages=(
            Page(
                index=0,
                # Column 2 block first in emission order, then Column 1 block
                blocks=(
                    Block(
                        id="b-col2",
                        type="text",
                        text="Колонка два",
                        bbox={"x0": 60, "y0": 10, "x1": 100, "y1": 50},
                    ),
                    Block(
                        id="b-col1",
                        type="text",
                        text="Колонка один",
                        bbox={"x0": 0, "y0": 10, "x1": 40, "y1": 50},
                    ),
                ),
            ),
        ),
    )
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(reading_order="geometry", chars_per_token=4.0), {})

    # With respect_layout=True (default), geometry orders col1 then col2
    chunks_geo = await chunker.chunk(doc, ChunkOptions(respect_layout=True))
    assert chunks_geo[0].block_ids == ("b-col1", "b-col2")

    # With respect_layout=False, emission order (b-col2, b-col1) is preserved
    chunks_raw = await chunker.chunk(doc, ChunkOptions(respect_layout=False))
    assert chunks_raw[0].block_ids == ("b-col2", "b-col1")


@pytest.mark.asyncio
async def test_pack_accumulated_tokens_with_interblock_newlines():
    """Packing 24 small blocks accounts for inter-block newlines."""
    # 24 blocks with text "12345678901234567890" (20 chars = 5 tokens each at chars_per_token=4.0)
    # Total unit tokens: 24 * 5 = 120 tokens.
    # At max_tokens=100, blocks must be split across chunks without overflowing 100 tokens.
    blocks = [
        Block(id=f"b{i}", type="text", text=f"block_{i:02d}_data_token_test") for i in range(24)
    ]
    doc = Document(
        id="doc-pack-nl",
        source="test",
        content_hash="h1",
        pages=(Page(index=0, blocks=tuple(blocks)),),
    )
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(chars_per_token=4.0), {})
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=100, min_tokens=10, overlap=0))
    assert len(chunks) >= 2
    for chunk in chunks:
        # Verify size with separator newlines strictly <= max_tokens
        token_count = math.ceil(len(chunk.text) / 4.0)
        assert token_count <= 100, f"Chunk token count {token_count} exceeds limit 100"


@pytest.mark.asyncio
async def test_cross_page_header_carryover_three_pages():
    """Continuation table across 3 pages keeps header."""
    p0_table = (
        "<table><thead><tr><th>H1</th><th>H2</th></tr></thead>"
        "<tbody><tr><td>A</td><td>B</td></tr></tbody></table>"
    )
    p1_table = "<table><tbody><tr><td>C</td><td>D</td></tr></tbody></table>"
    p2_table = "<table><tbody><tr><td>E</td><td>F</td></tr></tbody></table>"
    doc = Document(
        id="doc-3pages",
        source="test",
        content_hash="h1",
        pages=(
            Page(index=0, blocks=(Block(id="p0-b0", type="table", text=p0_table),)),
            Page(index=1, blocks=(Block(id="p1-b0", type="table", text=p1_table),)),
            Page(index=2, blocks=(Block(id="p2-b0", type="table", text=p2_table),)),
        ),
    )
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(chars_per_token=4.0), {})
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=35, overlap=0))
    assert len(chunks) == 3
    # Both page 1 and page 2 must have received the carried-over header
    assert "<th>H1</th>" in chunks[0].text
    assert "<th>H1</th>" in chunks[1].text
    assert "<th>H1</th>" in chunks[2].text
    assert "<td>E</td>" in chunks[2].text


def test_tokenizer_no_truncation_strips_file_truncation(tmp_path):
    """Tokenizers loaded from file must have truncation disabled."""
    from tokenizers import Tokenizer, models, pre_tokenizers

    tok = Tokenizer(models.BPE())
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.add_tokens(["w1", "w2", "w3", "w4", "w5"])
    tok.enable_truncation(max_length=2)
    path = tmp_path / "tok.json"
    tok.save(str(path))

    # _load_tokenizer must strip the max_length=2 truncation
    loaded = _load_tokenizer(str(path))
    assert loaded is not None
    encoded = loaded.encode("w1 w2 w3 w4 w5")
    assert len(encoded.ids) == 5, f"Expected 5 tokens without truncation, got {len(encoded.ids)}"
