"""Recognition evidence survives layout grouping without using detector confidence."""

import pytest
from ocrrag_core import RawDoc
from ocrrag_plugin_ocr_paddle import Line, PaddleOcr, PaddleSettings, Region
from ocrrag_plugin_ocr_paddle.confidence import confidence_attrs, recognition_score
from paddle_fakes import FakeLayout, FakeRecognizer, FakeTableParser, png_bytes


def test_low_numeric_line_is_visible_despite_high_page_mean():
    attrs = confidence_attrs(
        [
            Line(text="a" * 1000, bbox=(0, 0, 100, 20), confidence=0.99),
            Line(text="224,68", bbox=(0, 20, 100, 40), confidence=0.2),
        ],
        0,
    )
    assert float(attrs["ocr.confidence.page.0.mean"]) > 0.98
    assert attrs["ocr.confidence.page.0.p10"] == "0.990000"
    assert attrs["ocr.confidence.page.0.numeric_min"] == "0.200000"
    assert 0 < float(attrs["ocr.confidence.page.0.low_char_fraction"]) < 0.01


def test_weighted_p10_is_based_on_characters_not_line_count():
    attrs = confidence_attrs(
        [
            Line(text="a" * 20, bbox=(0, 0, 100, 20), confidence=0.2),
            Line(text="b" * 80, bbox=(0, 20, 100, 40), confidence=0.99),
        ],
        2,
    )
    assert attrs["ocr.confidence.page.2.p10"] == "0.200000"
    assert attrs["ocr.confidence.page.2.low_char_fraction"] == "0.200000"
    assert "ocr.confidence.page.2.numeric_min" not in attrs
    assert confidence_attrs([], 0) == {}


@pytest.mark.parametrize("value", [None, "bad", float("nan"), float("inf"), -1])
def test_invalid_score_is_not_confident(value):
    assert recognition_score(value) == 0


async def test_table_layout_score_does_not_replace_recognizer_evidence():
    engine = PaddleOcr(
        recognizer=FakeRecognizer(
            reply=[Line(text="224,68", bbox=(10, 20, 100, 40), confidence=0.2)]
        ),
        layout=FakeLayout(regions=[Region(kind="table", bbox=(0, 0, 200, 200), confidence=0.99)]),
        tables=FakeTableParser(reply="<table><tr><td>224,68</td></tr></table>"),
    )
    await engine.setup(PaddleSettings(dpi=72), {})
    try:
        doc = await engine.to_document(
            RawDoc(uri="table.png", data=png_bytes(), media_type="image/png")
        )
        assert doc.attrs["ocr.confidence.page.0.numeric_min"] == "0.200000"
        assert doc.pages[0].blocks[0].tables
        assert doc.pages[0].blocks[0].confidence == 0.99
    finally:
        await engine.aclose()
