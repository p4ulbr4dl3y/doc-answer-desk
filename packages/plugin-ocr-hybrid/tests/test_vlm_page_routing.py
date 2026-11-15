"""Layout-driven escalation is a decision about one page, with the reason it was made."""

from __future__ import annotations

import re

from fakes import FakeEngine, make_raster_pdf, make_table_doc
from ocrrag_core import BBox, Block, Document, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from ocrrag_plugin_ocr_hybrid.router import VlmRoute, layout_reason, vlm_routes

TEXT = "Строка обычного текста без таблицы и без колонок."


def page(index: int, *blocks: Block) -> Page:
    return Page(index=index, width=600, height=800, blocks=blocks, ordered=True)


def text_block(block_id: str) -> Block:
    return Block(id=block_id, text=TEXT, bbox=BBox(x0=50, y0=100, x1=550, y1=120))


def table_block(block_id: str) -> Block:
    return Block(
        id=block_id,
        type="table",
        text="<table><tr><td>Данные</td></tr></table>",
        bbox=BBox(x0=50, y0=300, x1=550, y1=500),
    )


def document(*pages: Page) -> Document:
    return Document(id="doc", source="scan", content_hash="hash", pages=pages)


def test_a_table_page_is_the_only_vlm_candidate() -> None:
    doc = document(page(0, text_block("a")), page(1, table_block("b")), page(2, text_block("c")))
    assert vlm_routes(doc, HybridSettings()) == (VlmRoute(page_index=1, reason="table"),)


def test_layout_reason_names_what_the_page_did() -> None:
    settings = HybridSettings()
    assert layout_reason((table_block("b"),), 600, settings) == "table"
    markup = Block(id="m", text="Итого\t1200\nНДС\t240", bbox=BBox(x0=0, y0=0, x1=100, y1=100))
    assert layout_reason((markup,), 600, settings) == "table_markup"
    left_top = Block(id="l1", text="Левая колонка", bbox=BBox(x0=50, y0=50, x1=250, y1=100))
    right_top = Block(id="r1", text="Правая колонка", bbox=BBox(x0=350, y0=50, x1=550, y1=100))
    left_low = Block(id="l2", text="Левая ниже", bbox=BBox(x0=50, y0=110, x1=250, y1=160))
    right_low = Block(id="r2", text="Правая ниже", bbox=BBox(x0=350, y0=110, x1=550, y1=160))
    assert layout_reason((left_top, right_top, left_low, right_low), 600, settings) == (
        "multi_column"
    )
    assert layout_reason((text_block("a"),), 600, settings) is None


def test_a_page_without_layout_doubt_is_not_escalated() -> None:
    assert vlm_routes(document(page(0, text_block("a"))), HybridSettings()) == ()


def _page_of(uri: str) -> int:
    match = re.search(r"#page=(\d+)$", uri)
    return int(match.group(1)) if match else 0


async def test_table_page_in_the_middle_sends_only_that_page_to_the_vlm() -> None:
    table_doc = make_table_doc("scan.pdf")
    plain_doc = document(page(0, text_block("a")))

    class PerPageEngine(FakeEngine):
        async def to_document(self, raw: RawDoc) -> Document:
            self.calls.append(raw)
            return table_doc if _page_of(raw.uri) == 1 else plain_doc

    fast, vlm = PerPageEngine(), PerPageEngine()
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="scan.pdf", data=make_raster_pdf(3), media_type="application/pdf")
        )
    finally:
        await engine.aclose()

    assert len(fast.calls) == 3
    assert len(vlm.calls) == 1, "only the table page warrants the VLM"
    assert vlm.calls[0].uri.endswith("#page=1")
    assert doc.attrs["hybrid.page.0.route"] == "fast"
    assert doc.attrs["hybrid.page.1.route"] == "vlm"
    assert doc.attrs["hybrid.page.2.route"] == "fast"
    assert doc.attrs["hybrid.page.1.layout_reason"] == "table"
    assert "hybrid.page.0.layout_reason" not in doc.attrs
    assert "hybrid.page.2.layout_reason" not in doc.attrs
    assert doc.attrs["hybrid.status"] == "accepted"
