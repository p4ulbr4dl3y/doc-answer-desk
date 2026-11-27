"""Line-level evidence must survive aggregation and trigger quality routing."""

import pytest
from fakes import FakeEngine, make_png
from ocrrag_core import Block, Document, Page, RawDoc, merge_user_attrs, user_attrs
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_hybrid import HybridOcr, HybridSettings
from ocrrag_plugin_ocr_hybrid.router import quality_reasons


def reading(**signals: str):
    return Document(
        id="d",
        source="scan",
        content_hash="hash",
        pages=(
            Page(
                index=0,
                width=300,
                height=400,
                blocks=(Block(id="b", text="Сумма 224,68 рублей", confidence=0.99),),
            ),
        ),
        attrs={"ocr.confidence.page.0." + key: value for key, value in signals.items()},
    )


@pytest.mark.parametrize(
    ("signals", "reason"),
    [
        ({"numeric_min": "0.2", "mean": "0.99"}, "low_numeric_confidence"),
        ({"p10": "0.2"}, "low_confidence_tail"),
        ({"numeric_min": "nan"}, "invalid_confidence_evidence"),
        ({"p10": "bad"}, "invalid_confidence_evidence"),
    ],
)
def test_bad_evidence_not_hidden_by_high_block_confidence(signals, reason):
    assert reason in quality_reasons(reading(**signals), HybridSettings())


async def test_numeric_line_escalates_without_layout_routing():
    class EvidenceEngine(FakeEngine):
        async def to_document(self, raw):
            self.calls.append(raw)
            return reading(numeric_min="0.2")

    fast, vlm = EvidenceEngine(), EvidenceEngine()
    engine = HybridOcr(fast, vlm)
    await engine.setup(HybridSettings(vlm_for_tables=False), PluginDeps())
    try:
        doc = await engine.to_document(
            RawDoc(uri="scan.png", data=make_png(), media_type="image/png")
        )
        assert len(vlm.calls) == 1
        assert "low_numeric_confidence" in doc.attrs["hybrid.reasons"]
        assert doc.attrs["hybrid.status"] == "needs_review"
    finally:
        await engine.aclose()


def test_fresh_evidence_cannot_be_overwritten_by_old_tags():
    fresh = {"ocr.confidence.page.0.numeric_min": "0.2"}
    old = {"ocr.confidence.page.0.numeric_min": "1.0", "tag": "finance"}
    assert user_attrs(old) == {"tag": "finance"}
    assert merge_user_attrs(fresh, old) == {**fresh, "tag": "finance"}
