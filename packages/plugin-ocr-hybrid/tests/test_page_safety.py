"""Negative routing cases use deterministic fake engines, never model/network calls."""

import asyncio
from typing import Any

import pytest
from fakes import FakeEngine, make_png, make_raster_pdf, make_table_doc
from ocrrag_core import Block, Document, OcrFailed, OcrTimeout, Page, RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings


def reply(text: str, confidence: float = 1.0) -> Document:
    return Document(
        id="candidate",
        source="scan",
        content_hash="hash",
        pages=(
            Page(
                index=0,
                width=600,
                height=800,
                blocks=(Block(id="b", text=text, confidence=confidence),),
            ),
        ),
    )


async def build(fast, vlm, **settings: Any):
    engine = HybridOcr(fast_engine=fast, vlm_engine=vlm)
    await engine.setup(HybridSettings(**settings), PluginDeps())
    return engine


@pytest.mark.parametrize(
    ("text", "confidence", "reason"),
    [
        ("", 1.0, "empty_ocr"),
        ("ab", 1.0, "short_ocr"),
        ("Ordinary recognized words", 0.1, "low_confidence"),
        ("\ufffd\ufffd\ufffd foo bar " * 12, 1.0, "garbled_unicode"),
    ],
)
async def test_quality_escalates_even_when_table_routing_disabled(text, confidence, reason):
    fast, vlm = FakeEngine(reply(text, confidence)), FakeEngine(reply("Recovered page text " * 12))
    engine = await build(fast, vlm, vlm_for_tables=False)
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert vlm.setup_called
    assert len(vlm.calls) == 1
    assert reason in doc.attrs["hybrid.reasons"]
    assert doc.attrs["hybrid.status"] == "accepted"
    assert doc.pages[0].blocks[0].text == "Recovered page text " * 12


@pytest.mark.parametrize(
    ("candidate", "reason"),
    [
        (reply(""), "empty_ocr"),
        (reply("short"), "possible_truncation"),
        (reply("Recognized but unreliable output", 0.1), "low_confidence"),
        (
            Document(id="empty", source="scan", content_hash="hash", pages=()),
            "unexpected_page_count",
        ),
    ],
)
async def test_invalid_vlm_keeps_fast_candidate(candidate, reason):
    fast = FakeEngine(make_table_doc())
    engine = await build(fast, FakeEngine(candidate))
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert doc.attrs["hybrid.route"] == "fast"
    assert reason in doc.attrs["hybrid.validation"]
    assert any(b.tables for b in doc.pages[0].blocks)


@pytest.mark.parametrize("error", [OcrFailed("private text"), OcrTimeout("private text")])
async def test_operational_vlm_failure_retains_result_without_exception_text(error):
    class Broken(FakeEngine):
        async def to_document(self, raw):
            raise error

    engine = await build(FakeEngine(make_table_doc()), Broken())
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert doc.attrs["hybrid.validation"] == "vlm_error:" + type(error).__name__
    assert "private text" not in str(doc.attrs)
    assert any(b.tables for b in doc.pages[0].blocks)


@pytest.mark.parametrize("error", [RuntimeError("bug"), asyncio.CancelledError()])
async def test_programming_errors_and_cancellation_propagate(error):
    class Broken(FakeEngine):
        async def to_document(self, raw):
            raise error

    engine = await build(FakeEngine(make_table_doc()), Broken())
    with pytest.raises(type(error)):
        await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))


@pytest.mark.parametrize("digital_extraction", [True, False])
async def test_raster_pdf_escalation_is_page_local(digital_extraction):
    class Alternating(FakeEngine):
        async def to_document(self, raw):
            self.calls.append(raw)
            return make_table_doc() if len(self.calls) == 2 else reply("Plain page text")

    fast, vlm = Alternating(), FakeEngine(make_table_doc())
    engine = await build(fast, vlm, digital_extraction=digital_extraction)
    raw = RawDoc(uri="three.pdf", data=make_raster_pdf(pages=3), media_type="application/pdf")
    doc = await engine.to_document(raw)
    assert len(fast.calls) == 3
    assert len(vlm.calls) == 1
    assert vlm.calls[0].media_type == "image/png"
    assert vlm.calls[0].uri == "three.pdf#page=1"
    assert [p.index for p in doc.pages] == [0, 1, 2]
    assert doc.attrs["hybrid.page.1.route"] == "vlm"
    assert doc.attrs["hybrid.page.0.route"] == "fast"
    assert len({b.id for p in doc.pages for b in p.blocks}) == sum(len(p.blocks) for p in doc.pages)
    assert doc.content_hash != "hash"
    assert doc.source == "three.pdf"


async def test_page_failure_marks_document_for_review():
    engine = await build(FakeEngine(make_table_doc()), FakeEngine(reply("")))
    doc = await engine.to_document(
        RawDoc(uri="scan.pdf", data=make_raster_pdf(), media_type="application/pdf")
    )
    assert doc.attrs["hybrid.page.0.status"] == "needs_review"
    assert doc.attrs["hybrid.status"] == "needs_review"


async def test_no_vlm_preserves_empty_page_but_requires_review():
    engine = await build(FakeEngine(reply("")), None, vlm_engine_name="")
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert doc.attrs["hybrid.validation"] == "vlm_unavailable"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("min_ocr_chars", -1),
        ("min_ocr_confidence", 1.1),
        ("min_vlm_text_ratio", -0.1),
    ],
)
def test_quality_thresholds_are_validated(field, value):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        HybridSettings(**{field: value})


async def test_vlm_cannot_silently_flatten_a_structured_table():
    candidate = reply("A sufficiently long plain text result " * 20)
    engine = await build(FakeEngine(make_table_doc()), FakeEngine(candidate))
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert "lost_table_structure" in doc.attrs["hybrid.validation"]
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert any(b.tables for b in doc.pages[0].blocks)


async def test_primary_vlm_is_validated_after_fast_setup_failure():
    from ocrrag_core import ConfigError

    class MissingFast(FakeEngine):
        async def setup(self, config, deps):
            raise ConfigError("not installed")

    engine = await build(MissingFast(), FakeEngine(reply("")))
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert doc.attrs["hybrid.route"] == "vlm"
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert doc.attrs["hybrid.validation"] == "invalid_primary"


async def test_page_decisions_and_ids_are_repeatable():
    engine = await build(FakeEngine(make_table_doc()), FakeEngine(make_table_doc()))
    raw = RawDoc(uri="scan.pdf", data=make_raster_pdf(pages=2), media_type="application/pdf")
    assert await engine.to_document(raw) == await engine.to_document(raw)


async def test_operational_primary_failure_can_recover_through_validated_vlm():
    class Broken(FakeEngine):
        async def to_document(self, raw):
            raise OcrTimeout("private model error")

    engine = await build(Broken(), FakeEngine(reply("Recovered readable page")))
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert doc.attrs["hybrid.status"] == "accepted"
    assert doc.attrs["hybrid.primary.error"] == "OcrTimeout"
    assert doc.attrs["hybrid.route"] == "vlm"
    assert "private model error" not in str(doc.attrs)


async def test_failure_of_both_engines_does_not_produce_accepted_empty_document():
    class Broken(FakeEngine):
        async def to_document(self, raw):
            raise OcrTimeout("private model error")

    engine = await build(Broken(), Broken())
    doc = await engine.to_document(RawDoc(uri="scan.png", data=make_png(), media_type="image/png"))
    assert doc.attrs["hybrid.status"] == "needs_review"
    assert not doc.pages
    assert doc.attrs["hybrid.validation"] == "vlm_error:OcrTimeout"


def test_generated_block_id_cannot_collide_with_an_existing_engine_id():
    from ocrrag_plugin_ocr_hybrid.engine import _ensure_deterministic_blocks

    doc = reply("Some readable content")
    page = doc.pages[0].model_copy(
        update={
            "blocks": (
                Block(id="12345678-p0-b1", text="first"),
                Block(id="12345678-p0-b1", text="second"),
            )
        }
    )
    doc = doc.model_copy(update={"pages": (page,)})
    fixed = _ensure_deterministic_blocks(doc, "scan", "12345678" + "a" * 56)
    assert len({b.id for b in fixed.pages[0].blocks}) == 2
    assert fixed == _ensure_deterministic_blocks(doc, "scan", "12345678" + "a" * 56)
