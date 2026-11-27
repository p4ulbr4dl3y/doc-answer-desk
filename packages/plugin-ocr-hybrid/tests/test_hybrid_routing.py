"""Unit tests for Hybrid OCR routing decisions."""

from __future__ import annotations

import pytest
from fakes import (
    FakeEngine,
    make_digital_pdf,
    make_mixed_pdf,
    make_png,
    make_table_doc,
)
from ocrrag_core import BBox, Block, Document, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings


@pytest.mark.asyncio
async def test_digital_pdf_bypasses_ocr():
    fast = FakeEngine()
    vlm = FakeEngine()
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(), PluginDeps())

    pdf_data = make_digital_pdf(
        "Digital contract with sufficiently long text to pass threshold and healthy word spacing."
    )
    raw = RawDoc(uri="договор.pdf", data=pdf_data, media_type="application/pdf")

    doc = await engine.to_document(raw)

    assert len(fast.calls) == 0, "digital PDF must bypass fast OCR engine"
    assert len(vlm.calls) == 0, "digital PDF must bypass VLM OCR engine"
    assert len(doc.pages) == 1
    joined = " ".join(b.text for b in doc.pages[0].blocks)
    assert "Digital contract" in joined

    await engine.aclose()


@pytest.mark.asyncio
async def test_office_document_bypasses_ocr():
    fast = FakeEngine()
    vlm = FakeEngine()
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(), PluginDeps())

    raw = RawDoc(
        uri="notes.md",
        data=b"# Heading\n\nSome text content.",
        media_type="text/markdown",
    )
    doc = await engine.to_document(raw)

    assert len(fast.calls) == 0, "office/text document must bypass fast engine"
    assert len(vlm.calls) == 0, "office/text document must bypass VLM engine"
    assert doc.title == "Heading"
    assert len(doc.pages) == 1
    assert doc.pages[0].blocks[0].type == "title"

    await engine.aclose()


@pytest.mark.asyncio
async def test_simple_scan_calls_fast_engine():
    fast = FakeEngine()
    vlm = FakeEngine()
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(), PluginDeps())

    raw = RawDoc(uri="скан.png", data=make_png(), media_type="image/png")
    doc = await engine.to_document(raw)

    assert len(fast.calls) == 1, "simple scan must call fast engine"
    assert len(vlm.calls) == 0, "simple scan must not call VLM engine"
    assert len(doc.pages) == 1
    assert "Распознанный текст на скане" in doc.pages[0].blocks[0].text

    await engine.aclose()


@pytest.mark.asyncio
async def test_table_scan_calls_vlm_engine():
    # Fast engine detects a table in its triage pass
    fast_reply = make_table_doc("таблица.png")
    fast = FakeEngine(reply=fast_reply)

    vlm_table = make_table_doc("таблица.png")
    vlm = FakeEngine(reply=vlm_table)

    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(vlm_for_tables=True), PluginDeps())

    raw = RawDoc(uri="таблица.png", data=make_png(), media_type="image/png")
    doc = await engine.to_document(raw)

    assert len(fast.calls) == 1, "fast engine runs triage"
    assert len(vlm.calls) == 1, "table scan must escalate to VLM engine"
    assert any(b.tables for b in doc.pages[0].blocks)

    await engine.aclose()


@pytest.mark.asyncio
async def test_complex_multicolumn_scan_calls_vlm_engine():
    # Fast engine emits multi-column layout
    b1 = Block(id="b1", type="text", text="Col 1 Top", bbox=BBox(x0=50, y0=50, x1=250, y1=100))
    b2 = Block(id="b2", type="text", text="Col 2 Top", bbox=BBox(x0=350, y0=50, x1=550, y1=100))
    b3 = Block(id="b3", type="text", text="Col 1 Bottom", bbox=BBox(x0=50, y0=110, x1=250, y1=160))
    b4 = Block(id="b4", type="text", text="Col 2 Bottom", bbox=BBox(x0=350, y0=110, x1=550, y1=160))
    multicolumn_page = Page(index=0, width=600, height=800, blocks=(b1, b2, b3, b4), ordered=True)
    multicolumn_doc = Document(
        id="multi", source="columns.png", content_hash="multihash", pages=(multicolumn_page,)
    )

    fast = FakeEngine(reply=multicolumn_doc)
    vlm = FakeEngine()

    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(vlm_for_tables=True), PluginDeps())

    raw = RawDoc(uri="columns.png", data=make_png(), media_type="image/png")
    await engine.to_document(raw)

    assert len(fast.calls) == 1
    assert len(vlm.calls) == 1, "multi-column layout must escalate to VLM engine"

    await engine.aclose()


@pytest.mark.asyncio
async def test_unhealthy_spacing_digital_pdf_falls_back_to_ocr():
    # 80 characters with no spaces
    unhealthy_pdf = make_digital_pdf("A" * 80)
    fast = FakeEngine()
    vlm = FakeEngine()

    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(), PluginDeps())

    raw = RawDoc(uri="bad_spacing.pdf", data=unhealthy_pdf, media_type="application/pdf")
    await engine.to_document(raw)

    assert len(fast.calls) == 1, "unhealthy spacing PDF must fall back to OCR"
    # The fake's tiny box does not cover the actual rendered text on this page.
    assert len(vlm.calls) == 1

    await engine.aclose()


@pytest.mark.asyncio
async def test_digital_extraction_disabled_setting():
    digital_pdf = make_digital_pdf(
        "Digital text with healthy word spacing that would otherwise bypass OCR."
    )
    fast = FakeEngine()
    vlm = FakeEngine()

    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(digital_extraction=False), PluginDeps())

    raw = RawDoc(uri="doc.pdf", data=digital_pdf, media_type="application/pdf")
    await engine.to_document(raw)

    assert len(fast.calls) == 1, "when digital_extraction is False, fast OCR must be called"

    await engine.aclose()


@pytest.mark.asyncio
async def test_vlm_disabled_for_tables_setting():
    fast_table = make_table_doc("таблица.png")
    fast = FakeEngine(reply=fast_table)
    vlm = FakeEngine()

    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(vlm_for_tables=False), PluginDeps())

    raw = RawDoc(uri="таблица.png", data=make_png(), media_type="image/png")
    await engine.to_document(raw)

    assert len(fast.calls) == 1
    assert len(vlm.calls) == 0, "when vlm_for_tables is False, VLM must not be called"

    await engine.aclose()


@pytest.mark.asyncio
async def test_mixed_pdf_routing():
    mixed_pdf = make_mixed_pdf()
    fast = FakeEngine()
    vlm = FakeEngine()

    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(), PluginDeps())

    raw = RawDoc(uri="mixed.pdf", data=mixed_pdf, media_type="application/pdf")
    doc = await engine.to_document(raw)

    assert len(doc.pages) == 2
    # Page 0 was digital, page 1 was scan
    assert "Digital first page" in doc.pages[0].blocks[0].text
    # Fast engine was called for the scan page
    assert len(fast.calls) == 1
    assert len(vlm.calls) == 0

    await engine.aclose()
