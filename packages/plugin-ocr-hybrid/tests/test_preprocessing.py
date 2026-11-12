"""Original-first preprocessing: no destructive transform and at most one retry."""

import asyncio
import io
from typing import Any

import pytest
from fakes import FakeEngine, make_png, make_raster_pdf, make_table_doc
from ocrrag_core import BBox, Block, Document, OcrTimeout, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from ocrrag_plugin_ocr_hybrid.preprocessing import candidate_failures, numeric_tokens, retry_scan
from PIL import Image, ImageDraw


def low_contrast():
    image = Image.new("RGB", (100, 140), (220, 220, 220))
    draw = ImageDraw.Draw(image)
    for y in range(15, 120, 15):
        draw.rectangle((10, y, 90, y + 4), fill=(150, 150, 150))
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def reading(text="Сумма 224,68 рублей", confidence=0.1):
    return Document(
        id="ocr",
        source="scan",
        content_hash="hash",
        pages=(
            Page(
                index=0,
                width=100,
                height=140,
                ordered=True,
                blocks=(
                    Block(
                        id="b",
                        text=text,
                        confidence=confidence,
                        bbox=BBox(x0=10, y0=15, x1=90, y1=30),
                    ),
                ),
            ),
        ),
    )


class SequenceEngine(FakeEngine):
    def __init__(self, *replies: Document | BaseException) -> None:
        super().__init__()
        self.replies = iter(replies)

    async def to_document(self, raw):
        self.calls.append(raw)
        result = next(self.replies)
        if isinstance(result, BaseException):
            raise result
        return result


async def hybrid(fast, vlm=None, **settings: object):
    engine = HybridOcr(fast, vlm)
    await engine.setup(
        HybridSettings(
            preprocess_scans=True,
            check_completeness=False,
            vlm_engine_name="" if vlm is None else "unlimited",
            **settings,
        ),
        PluginDeps(),
    )
    return engine


async def test_original_first_retry_preserves_geometry_and_input():
    original, recovered = reading(), reading(confidence=0.95)
    fast = SequenceEngine(original, recovered)
    engine = await hybrid(fast)
    data = low_contrast()
    doc = await engine.to_document(RawDoc(uri="photo.png", data=data, media_type="image/png"))
    assert len(fast.calls) == 2
    assert fast.calls[0].data == data
    assert fast.calls[1].data != data
    assert fast.calls[1].uri == "photo.png"
    assert doc.pages == recovered.pages
    assert doc.pages[0].blocks[0].bbox == original.pages[0].blocks[0].bbox
    assert doc.attrs["hybrid.status"] == "accepted"
    assert doc.attrs["hybrid.preprocess.selected"] == "contrast"
    with Image.open(io.BytesIO(fast.calls[1].data)) as image:
        assert image.size == (100, 140)


@pytest.mark.parametrize(("enabled", "confidence"), [(False, 0.1), (True, 0.95)])
async def test_disabled_or_healthy_results_do_not_retry(enabled, confidence):
    fast = SequenceEngine(reading(confidence=confidence))
    engine = HybridOcr(fast)
    await engine.setup(HybridSettings(preprocess_scans=enabled, vlm_engine_name=""), PluginDeps())
    await engine.to_document(RawDoc(uri="scan.png", data=low_contrast(), media_type="image/png"))
    assert len(fast.calls) == 1


async def test_clean_high_contrast_image_does_not_get_a_noop_retry():
    fast = SequenceEngine(reading())
    engine = await hybrid(fast)
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert len(fast.calls) == 1
    assert doc.attrs["hybrid.preprocess"] == "no_change"
    assert doc.attrs["hybrid.status"] == "needs_review"


@pytest.mark.parametrize(
    "error", [OcrTimeout("secret"), RuntimeError("bug"), asyncio.CancelledError()]
)
async def test_retry_failure_policy(error):
    original = reading()
    fast = SequenceEngine(error)
    raw = RawDoc(uri="scan", data=low_contrast(), media_type="image/png")
    if isinstance(error, OcrTimeout):
        doc, attrs = await retry_scan(raw, original, fast, HybridSettings(preprocess_scans=True))
        assert doc == original
        assert attrs["hybrid.preprocess.validation"] == "retry_error:OcrTimeout"
        assert "secret" not in str(attrs)
    else:
        with pytest.raises(type(error)):
            await retry_scan(raw, original, fast, HybridSettings(preprocess_scans=True))


async def test_changed_number_requires_review_even_when_vlm_agrees_with_original():
    original = reading()
    fast = SequenceEngine(original, reading("Сумма 224,88 рублей", 0.95))
    vlm = SequenceEngine(reading(confidence=0.99))
    engine = await hybrid(fast, vlm)
    data = low_contrast()
    doc = await engine.to_document(RawDoc(uri="scan", data=data, media_type="image/png"))
    assert doc.pages == original.pages
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert "numeric_conflict" in doc.attrs["hybrid.validation"]
    assert vlm.calls[0].data == data
    assert len(fast.calls) == 2


async def test_rejected_retry_escalates_using_original_not_processed_image():
    fast = SequenceEngine(reading(), reading(confidence=0.1))
    vlm = SequenceEngine(reading(confidence=0.99))
    engine = await hybrid(fast, vlm)
    data = low_contrast()
    doc = await engine.to_document(RawDoc(uri="scan", data=data, media_type="image/png"))
    assert doc.attrs["hybrid.status"] == "accepted"
    assert vlm.calls[0].data == data
    assert fast.calls[1].data != data
    assert "low_confidence" in doc.attrs["hybrid.preprocess.validation"]


async def test_pdf_and_direct_image_share_the_same_retry_path(monkeypatch):
    import ocrrag_plugin_ocr_hybrid.engine as module

    original_render = module.render_page

    def render(*args: Any, **kwargs: Any):
        from dataclasses import replace

        return replace(original_render(*args, **kwargs), png=low_contrast(), width=100, height=140)

    monkeypatch.setattr(module, "render_page", render)
    fast = SequenceEngine(reading(), reading(confidence=0.99))
    engine = await hybrid(fast, digital_extraction=False)
    doc = await engine.to_document(
        RawDoc(uri="scan.pdf", data=make_raster_pdf(), media_type="application/pdf")
    )
    assert len(fast.calls) == 2
    assert doc.attrs["hybrid.page.0.preprocess.selected"] == "contrast"
    assert doc.attrs["hybrid.status"] == "accepted"


def test_table_numbers_are_not_counted_twice_or_from_html_attributes():
    table = make_table_doc()
    assert numeric_tokens(table) == {"1": 2, "2": 2}
    html = reading('<table border="999"><tr><td>224,68</td></tr></table>')
    assert numeric_tokens(html) == {"224,68": 1}


def test_numeric_check_keeps_decimal_signs_and_multiplicity():
    settings = HybridSettings()
    original = reading("−12,50 и −12,50", 0.99)
    assert "numeric_conflict" in candidate_failures(original, reading("−12,50", 0.99), settings)
    assert "numeric_conflict" in candidate_failures(
        original, reading("12,50 и 12,50", 0.99), settings
    )
    assert "numeric_conflict" not in candidate_failures(
        reading("Текст без чисел", 0.99), reading("Текст с числом 224,68", 0.99), settings
    )


async def test_decode_failure_keeps_original_candidate():
    original = reading()
    doc, attrs = await retry_scan(
        RawDoc(uri="broken.png", data=b"not an image", media_type="image/png"),
        original,
        SequenceEngine(),
        HybridSettings(preprocess_scans=True),
    )
    assert doc == original
    assert attrs == {"hybrid.preprocess": "decode_failed"}


async def test_vlm_numeric_replacement_is_checked_without_preprocessing():
    fast = SequenceEngine(reading())
    vlm = SequenceEngine(reading("Сумма 224,88 рублей", 0.99))
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(preprocess_scans=False), PluginDeps())
    doc = await engine.to_document(
        RawDoc(uri="scan.png", data=low_contrast(), media_type="image/png")
    )
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert "numeric_conflict" in doc.attrs["hybrid.validation"]
    assert doc.pages[0].blocks[0].text == "Сумма 224,68 рублей"
    assert len(fast.calls) == 1
