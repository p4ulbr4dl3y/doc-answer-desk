"""A healthy text layer is not evidence that the layout built from it is healthy."""

from __future__ import annotations

from fakes import FakeEngine, make_digital_pdf
from ocrrag_core import BBox, Block, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from ocrrag_plugin_ocr_hybrid.router import digital_page_defect

TEXT = "Договор поставки серверного оборудования, пункт четыре"


def page(*boxes: tuple[float, float, float, float], text: str = TEXT) -> Page:
    return Page(
        index=0,
        width=600,
        height=800,
        blocks=tuple(
            Block(id=str(i), text=text, bbox=BBox(x0=x0, y0=y0, x1=x1, y1=y1))
            for i, (x0, y0, x1, y1) in enumerate(boxes)
        ),
    )


def test_healthy_digital_page_is_trusted():
    settings = HybridSettings()
    assert digital_page_defect(page((50, 100, 550, 120)), TEXT, settings) is None


def test_vertical_blocks_are_not_trusted():
    # A rotated page comes back as tall narrow strips holding all of the layer.
    settings = HybridSettings()
    assert digital_page_defect(page((37, 414, 198, 782), (87, 670, 98, 781)), TEXT, settings) == (
        "vertical_text"
    )


def test_a_short_vertical_box_is_not_rotation_evidence():
    short = "Итого\nНДС 20 %"
    settings = HybridSettings()
    assert digital_page_defect(page((200, 100, 210, 300), text=short), short, settings) is None


def test_blocks_holding_less_than_the_layer_are_not_trusted():
    settings = HybridSettings()
    assert digital_page_defect(page((50, 100, 550, 120)), TEXT + "\nвторая строка", settings) == (
        "text_layer_lost"
    )


async def test_rotated_digital_page_is_read_instead_of_trusted(monkeypatch):
    import ocrrag_plugin_ocr_hybrid.engine as module

    rotated = page((37, 414, 198, 782), (87, 670, 98, 781))
    monkeypatch.setattr(module, "extract_digital_pdf_pages", lambda *_: ([rotated], [TEXT], 0))
    fast, vlm = FakeEngine(), FakeEngine()
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(check_completeness=False), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="rotated.pdf", data=make_digital_pdf(), media_type="application/pdf")
        )
        assert len(fast.calls) == 1
        assert doc.attrs["hybrid.page.0.native_bypass_rejected"] == "vertical_text"
        assert doc.attrs["hybrid.page.0.route"] != "digital"
    finally:
        await engine.aclose()


async def test_healthy_digital_page_still_bypasses_ocr():
    fast, vlm = FakeEngine(), FakeEngine()
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(check_completeness=False), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="digital.pdf", data=make_digital_pdf(), media_type="application/pdf")
        )
        assert not fast.calls
        assert doc.attrs["hybrid.page.0.route"] == "digital"
        assert doc.attrs["hybrid.page.0.status"] == "accepted"
    finally:
        await engine.aclose()
