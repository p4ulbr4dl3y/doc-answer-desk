"""Suspicious native bypass and incomplete OCR are checked independently."""

import io

from fakes import FakeEngine, make_digital_pdf
from ocrrag_core import BBox, Block, Document, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from PIL import Image, ImageDraw


def raster():
    # Thin strokes, as text rasterizes at coverage-check scale: a solid block reads as a plate.
    image = Image.new("RGB", (200, 300), "white")
    draw = ImageDraw.Draw(image)
    for y in (20, 30, 180, 190):
        draw.rectangle((20, y, 180, y + 1), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def reply(complete):
    blocks = [Block(id="a", text="Recognized heading", bbox=BBox(x0=20, y0=20, x1=180, y1=40))]
    if complete:
        blocks.append(
            Block(id="b", text="Recovered body", bbox=BBox(x0=20, y0=180, x1=180, y1=220))
        )
    return Document(
        id="d",
        source="scan",
        content_hash="hash",
        pages=(
            Page(
                index=0,
                width=200,
                height=300,
                blocks=tuple(blocks),
            ),
        ),
    )


async def run(fast_complete, vlm_complete):
    fast, vlm = FakeEngine(reply(fast_complete)), FakeEngine(reply(vlm_complete))
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="scan.png", data=raster(), media_type="image/png")
        )
        return doc, fast, vlm
    finally:
        await engine.aclose()


async def test_confident_heading_only_escalates_and_complete_vlm_is_accepted():
    doc, _, vlm = await run(False, True)
    assert len(vlm.calls) == 1
    assert "uncovered_foreground" in doc.attrs["hybrid.reasons"]
    assert doc.attrs["hybrid.status"] == "accepted"
    assert doc.attrs["hybrid.route"] == "vlm"


async def test_vlm_is_not_accepted_if_it_also_misses_the_body():
    doc, _, _ = await run(False, False)
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert "uncovered_foreground" in doc.attrs["hybrid.validation"]


async def test_complete_primary_does_not_call_vlm():
    doc, _, vlm = await run(True, False)
    assert not vlm.calls
    assert doc.attrs["hybrid.status"] == "accepted"


async def test_native_header_over_large_image_does_not_bypass_ocr():
    pdf = make_digital_pdf()
    # Add an image to the real PDF fixture; PDFium repairs the fixture's minimal xref.
    pdf = pdf.replace(b"/Font << /F1 4 0 R >>", b"/Font << /F1 4 0 R >> /XObject << /Im0 6 0 R >>")
    pdf = pdf.replace(b"BT /F1", b"q 400 0 0 500 50 100 cm /Im0 Do Q BT /F1")
    # The stream length in this intentionally minimal fixture must follow the new bytes.
    import re

    content = re.search(rb"5 0 obj << /Length \d+ >> stream\n(.*?)\nendstream", pdf, re.S).group(1)
    pdf = re.sub(
        rb"5 0 obj << /Length \d+", b"5 0 obj << /Length " + str(len(content)).encode(), pdf
    )
    pdf = pdf.replace(
        b"xref\n",
        b"6 0 obj << /Type /XObject /Subtype /Image /Width 1 /Height 1 "
        b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >> stream\n"
        b"\xff\nendstream\nendobj\nxref\n",
        1,
    )
    fast, vlm = FakeEngine(), FakeEngine()
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(check_completeness=True), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="mixed.pdf", data=pdf, media_type="application/pdf")
        )
        assert len(fast.calls) == 1
        assert doc.attrs["hybrid.page.0.native_bypass_rejected"] == "large_raster_or_form"
        assert doc.attrs["ocr"] == "hybrid"
    finally:
        await engine.aclose()


async def test_multiframe_tiff_is_routed_per_frame_not_rejected_as_one_page():
    output = io.BytesIO()
    frames = [Image.new("RGB", (200, 300), "white") for _ in range(2)]
    frames[0].save(output, format="TIFF", save_all=True, append_images=frames[1:])
    fast, vlm = FakeEngine(), FakeEngine()
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(), PluginDeps())
    try:
        raw = RawDoc(uri="scan.tiff", data=output.getvalue(), media_type="image/tiff")
        doc = await engine.to_document(raw)
        assert len(fast.calls) == 2
        assert not vlm.calls
        assert [p.index for p in doc.pages] == [0, 1]
        assert doc.media_type == "image/tiff"
        assert doc.attrs["hybrid.status"] == "accepted"
        assert doc.source == raw.uri
    finally:
        await engine.aclose()


async def test_pageless_document_is_not_accepted(monkeypatch):
    import ocrrag_plugin_ocr_hybrid.engine as module
    import pytest
    from ocrrag_core import OcrFailed

    monkeypatch.setattr(module, "extract_digital_pdf_pages", lambda *_: ([], [], 0))
    fast, vlm = FakeEngine(), FakeEngine()
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(), PluginDeps())
    try:
        with pytest.raises(OcrFailed, match="contains no pages"):
            await engine.to_document(
                RawDoc(uri="empty.pdf", data=make_digital_pdf(), media_type="application/pdf")
            )
        assert not fast.calls
        assert not vlm.calls
    finally:
        await engine.aclose()
