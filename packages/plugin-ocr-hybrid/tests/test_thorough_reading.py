"""A person may overrule the router: `RawDoc.effort="thorough"` goes straight to the VLM."""

from __future__ import annotations

import pytest
from fakes import FakeEngine, make_digital_pdf, make_png, make_raster_pdf
from ocrrag_core import Document, RawDoc, TransientError
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings


async def _engine(fast: FakeEngine | None, vlm: FakeEngine | None) -> HybridOcr:
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(check_completeness=False), PluginDeps())
    return engine


@pytest.mark.asyncio
async def test_a_thorough_page_skips_the_fast_engine_and_says_who_asked():
    fast, vlm = FakeEngine(), FakeEngine()
    engine = await _engine(fast, vlm)

    doc = await engine.to_document(
        RawDoc(uri="скан.png", data=make_png(), media_type="image/png", effort="thorough")
    )

    assert len(fast.calls) == 0, "the fast reading is exactly what the person overruled"
    assert len(vlm.calls) == 1
    assert doc.attrs["hybrid.route"] == "vlm"
    assert doc.attrs["hybrid.status"] == "accepted"
    assert doc.attrs["hybrid.reasons"] == "requested"


@pytest.mark.asyncio
async def test_the_engine_s_own_choice_is_unchanged_without_the_request():
    fast, vlm = FakeEngine(), FakeEngine()
    engine = await _engine(fast, vlm)

    doc = await engine.to_document(RawDoc(uri="скан.png", data=make_png(), media_type="image/png"))

    assert len(fast.calls) == 1
    assert len(vlm.calls) == 0
    assert doc.attrs["hybrid.route"] == "fast"


@pytest.mark.asyncio
async def test_every_scanned_page_of_a_thorough_document_goes_to_the_vlm():
    fast, vlm = FakeEngine(), FakeEngine()
    engine = await _engine(fast, vlm)

    doc = await engine.to_document(
        RawDoc(
            uri="скан.pdf",
            data=make_raster_pdf(pages=2),
            media_type="application/pdf",
            effort="thorough",
        )
    )

    assert len(fast.calls) == 0
    assert [raw.effort for raw in vlm.calls] == ["thorough", "thorough"]
    assert [doc.attrs[f"hybrid.page.{index}.route"] for index in range(2)] == ["vlm", "vlm"]
    assert doc.attrs["hybrid.status"] == "accepted"


@pytest.mark.asyncio
async def test_a_healthy_text_layer_is_not_a_reading_to_improve():
    fast, vlm = FakeEngine(), FakeEngine()
    engine = await _engine(fast, vlm)
    text = "Digital contract with sufficiently long text to pass threshold and healthy spacing."

    doc = await engine.to_document(
        RawDoc(
            uri="договор.pdf",
            data=make_digital_pdf(text),
            media_type="application/pdf",
            effort="thorough",
        )
    )

    # The file's own text is exact; a model reading a picture of it can only do worse.
    assert len(vlm.calls) == 0
    assert doc.attrs["hybrid.page.0.route"] == "digital"


@pytest.mark.asyncio
async def test_an_empty_thorough_reading_is_still_not_accepted():
    empty = Document(id="", source="", content_hash="x", pages=())
    engine = await _engine(FakeEngine(), FakeEngine(reply=empty))

    doc = await engine.to_document(
        RawDoc(uri="скан.png", data=make_png(), media_type="image/png", effort="thorough")
    )

    assert doc.attrs["hybrid.status"] == "needs_review"
    assert "empty_ocr" in doc.attrs["hybrid.validation"]


@pytest.mark.asyncio
async def test_a_failing_vlm_is_the_caller_s_error_not_a_quiet_fast_reading():
    class Failing(FakeEngine):
        async def to_document(self, raw: RawDoc) -> Document:
            raise TransientError("model is down")

    fast = FakeEngine()
    engine = await _engine(fast, Failing())

    with pytest.raises(TransientError):
        await engine.to_document(
            RawDoc(uri="скан.png", data=make_png(), media_type="image/png", effort="thorough")
        )
    assert len(fast.calls) == 0


@pytest.mark.asyncio
async def test_thorough_is_declared_only_when_there_is_a_cheaper_reading_to_skip():
    both = await _engine(FakeEngine(), FakeEngine())
    only_vlm = HybridOcr(fast_engine=None, vlm_engine=FakeEngine())

    assert both.capabilities.thorough is True
    assert HybridOcr.capabilities.thorough is False, "an engine that was not set up offers nothing"
    assert only_vlm.capabilities.thorough is False
