"""One chunker, two OCR shapes: paddle layout pages and Unlimited pages.

Both engines implement `ocr@1`, but they answer two questions differently. Paddle says its
line detector's order is the reading order (`Page.ordered=True`); Unlimited leaves the page
unordered and the chunker rebuilds the order from geometry. And a table block carries
`<table>` markup only when the structure model could be trusted: paddle falls back to the
page-detector lines, Unlimited always has markup. These tests pin the chunker's half of that
contract, so a change on either side cannot silently lose text.
"""

from __future__ import annotations

import math

from ocrrag_core import BBox, Block, ChunkOptions, Document, Page
from ocrrag_plugin_chunker_layout import LayoutChunker, LayoutSettings


def _tokens(text: str) -> int:
    """The chunker's default fallback counter: `chars_per_token=4`."""
    return max(1, math.ceil(len(text) / 4))


def _document(pages: list[Page]) -> Document:
    return Document(id="doc", source="synthetic", content_hash="0", pages=tuple(pages))


async def _chunks(doc: Document, max_tokens: int) -> list:
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(chars_per_token=4.0), {})
    chunks = await chunker.chunk(doc, ChunkOptions(max_tokens=max_tokens, overlap=0, min_tokens=0))
    await chunker.aclose()
    return chunks


async def test_a_table_block_without_markup_is_read_as_text() -> None:
    # Paddle emits `type="table"` with the page-detector lines when the crop parser cannot
    # be trusted (ADR-0045). There are no rows to split, and inventing markup would put
    # `<table>` tags into the index.
    lines = [f"строка {index} с данными" for index in range(12)]
    doc = _document([Page(index=0, blocks=(Block(id="t", type="table", text="\n".join(lines)),))])

    chunks = await _chunks(doc, max_tokens=10)

    assert len(chunks) > 1, "an oversize text block must still be split"
    joined = "\n".join(chunk.text for chunk in chunks)
    assert "<table" not in joined
    assert [line for line in joined.split("\n") if line] == lines
    for chunk in chunks:
        assert _tokens(chunk.text) <= 11, "budget overrun"


async def test_plain_table_blocks_are_not_deduped_like_markup_rows() -> None:
    # Header dedup is markup-only: without `<tr>` there is no row to compare, so a repeated
    # first line is content that happens to repeat, not a table header to drop.
    first = "Наименование показателя\nЗначение"
    second = "Наименование показателя\nДругое значение"
    doc = _document(
        [
            Page(index=0, blocks=(Block(id="a", type="table", text=first),)),
            Page(index=1, blocks=(Block(id="b", type="table", text=second),)),
        ]
    )

    chunks = await _chunks(doc, max_tokens=10_000)

    text = "\n".join(chunk.text for chunk in chunks)
    assert text.count("Наименование показателя") == 2
    assert "Другое значение" in text


async def test_both_engine_shapes_keep_every_word() -> None:
    paragraphs = [
        "Договор оказания услуг\nгород Москва",
        "Исполнитель обязуется оказать услуги по заданию Заказчика",
        "Оплата производится в течение пяти рабочих дней",
    ]
    # Paddle: one block per paragraph, the page already claims reading order.
    paddle = _document(
        [
            Page(
                index=0,
                ordered=True,
                blocks=tuple(
                    Block(
                        id=f"p{index}",
                        type="text",
                        text=text,
                        bbox=BBox(x0=0, y0=index * 100, x1=600, y1=index * 100 + 80),
                    )
                    for index, text in enumerate(paragraphs)
                ),
            )
        ]
    )
    # Unlimited: one block per line, the chunker rebuilds the order from geometry.
    lines = [line for text in paragraphs for line in text.split("\n")]
    unlimited = _document(
        [
            Page(
                index=0,
                blocks=tuple(
                    Block(
                        id=f"l{index}",
                        type="text",
                        text=line,
                        bbox=BBox(x0=0, y0=index * 20, x1=600, y1=index * 20 + 18),
                    )
                    for index, line in enumerate(lines)
                ),
            )
        ]
    )

    paddle_chunks = await _chunks(paddle, max_tokens=20)
    unlimited_chunks = await _chunks(unlimited, max_tokens=20)

    def words(chunks: list) -> list[str]:
        return sorted("\n".join(chunk.text for chunk in chunks).split())

    assert words(paddle_chunks) == words(unlimited_chunks)
    assert words(paddle_chunks) == sorted(" ".join(paragraphs).split())
    for chunk in [*paddle_chunks, *unlimited_chunks]:
        assert _tokens(chunk.text) <= 21, "budget overrun"
