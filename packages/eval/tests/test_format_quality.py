"""Quality scoring checks real errors, missing pages and the OCR port, not a replay score."""

from __future__ import annotations

import json
from pathlib import Path

import anyio
import pytest
from ocrrag_core import (
    BBox,
    Block,
    ConfigError,
    Document,
    Page,
    RawDoc,
    TableCell,
    TableData,
    TableRow,
)
from ocrrag_core.testing import FakeOcr
from ocrrag_eval.format_ocr import recognize_rasters
from ocrrag_eval.format_quality import bbox_iou, cell_f1, error_rate, page_bbox_iou, score_quality
from ocrrag_eval.formats import evaluate_format_corpus

CORPUS = Path(__file__).resolve().parents[3] / "data/golden/formats"


def test_character_and_word_errors_include_insertions_deletions_and_empty_refs() -> None:
    assert error_rate("кот", "кит") == pytest.approx(1 / 3)
    assert error_rate("one two", "one three two", words=True) == pytest.approx(0.5)
    assert error_rate("a", "abc") == 2.0
    assert error_rate("", "") == 0
    assert error_rate("", "hallucination") == 1
    assert error_rate("é\n  x", "e\u0301 x") == 0


def test_table_cell_f1_counts_missing_extra_and_misplaced_cells() -> None:
    table = TableData(rows=(TableRow(cells=(TableCell(text="B"), TableCell(text="A"))),))
    page = Page(index=0, blocks=(Block(id="b", type="table", text="", tables=(table,)),))
    assert cell_f1([[["A", "B"]]], page) == 0
    assert cell_f1([[["B", "A", "C"]]], page) == pytest.approx(4 / 5)
    assert cell_f1([], Page(index=0)) == 1


def test_bbox_iou_scales_coordinates_and_penalizes_extra_and_missing_boxes() -> None:
    a = BBox(x0=0, y0=0, x1=10, y1=10)
    b = BBox(x0=5, y0=0, x1=15, y1=10)
    assert bbox_iou(a, b) == pytest.approx(1 / 3)
    page = Page(index=0, width=100, height=200, blocks=(Block(id="x", text="x", bbox=a),))
    assert page_bbox_iou([[0, 0, 0.1, 0.05]], page) == 1
    assert page_bbox_iou([[0, 0, 0.1, 0.05], [0.5, 0.5, 0.6, 0.6]], page) == 0.5
    assert page_bbox_iou([[0, 0, 0.1, 0.05]], Page(index=0)) == 0


def test_missing_and_duplicate_pages_and_unannotated_metrics() -> None:
    doc = Document(id="x", source="x", content_hash="x", pages=())
    result = score_quality(doc, [{"text": "hello", "tables": [[["x"]]], "boxes": [[0, 0, 1, 1]]}])
    assert result["cer"] == {"mean": 1, "pages": 1}
    assert result["cell_f1"]["mean"] == 0
    assert result["bbox_iou"]["mean"] == 0
    assert score_quality(doc, [{}])["cer"] == {"mean": None, "pages": 0}
    duplicate = doc.model_copy(update={"pages": (Page(index=0), Page(index=0))})
    with pytest.raises(ConfigError, match="duplicate"):
        score_quality(duplicate, [{"text": "hello"}])


def test_port_is_invoked_and_bad_ocr_is_not_given_a_perfect_score() -> None:
    class BadOcr(FakeOcr):
        def __init__(self) -> None:
            super().__init__()
            self.calls: list[str] = []

        async def to_document(self, raw: RawDoc) -> Document:
            self.calls.append(raw.uri)
            return Document(
                id=raw.uri,
                source=raw.uri,
                content_hash="test",
                pages=(Page(index=0, blocks=(Block(id="bad", text="incorrect"),)),),
            )

    engine = BadOcr()
    specs = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))["cases"]
    predictions = anyio.run(recognize_rasters, CORPUS, engine, specs)
    assert len(engine.calls) == 7
    summary = evaluate_format_corpus(CORPUS, ocr_predictions=predictions).to_dict()
    assert summary["quality"]["cer"]["pages"] == 8
    assert summary["quality"]["cer"]["mean"] > 0
    assert summary["quality"]["cell_f1"]["mean"] == 0.5
    assert summary["quality"]["bbox_iou"]["mean"] == 0
    assert summary["passed_cases"] < summary["total_cases"]  # multi-frame OCR lost pages


def test_default_does_not_claim_raster_ocr_scores() -> None:
    summary = evaluate_format_corpus(CORPUS).to_dict()
    assert summary["quality"]["cer"] == {"mean": None, "pages": 0}
    raster = next(c for c in summary["cases"] if c["file"] == "scan_alpha.png")
    assert raster["quality"] is None
    assert raster["phrase_recall"] is None
    assert summary["quality"]["cell_f1"] == {"mean": 1.0, "pages": 1}
    with pytest.raises(ConfigError, match="missing OCR prediction"):
        evaluate_format_corpus(CORPUS, ocr_predictions={})


def test_merged_cells_do_not_shift_following_rows() -> None:
    table = TableData(
        rows=(
            TableRow(cells=(TableCell(text="A", rowspan=2), TableCell(text="B"))),
            TableRow(cells=(TableCell(text="C"),)),
        )
    )
    page = Page(index=0, blocks=(Block(id="b", text="", type="table", tables=(table,)),))
    assert cell_f1([[["A", "B"], ["", "C"]]], page) == 1


def test_cli_ocr_quality_gate_uses_predictions_and_closes_engine(monkeypatch, capsys) -> None:
    from ocrrag_core import Registry
    from ocrrag_eval.cli import main

    class BadOcr(FakeOcr):
        async def to_document(self, raw: RawDoc) -> Document:
            return Document(
                id=raw.uri,
                source=raw.uri,
                content_hash="x",
                pages=(Page(index=0, blocks=(Block(id="x", text="wrong"),)),),
            )

    engine = BadOcr()

    def load(registry: Registry) -> int:
        registry.register_instance("ocr", engine)
        return 1

    monkeypatch.setattr(Registry, "load", load)
    assert main(["formats", "--corpus", str(CORPUS), "--ocr-plugin", "fake", "--max-cer", "0"]) == 2
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert "OCR quality gate failed" in output.err
    assert report["ocr_quality"]["cer"]["mean"] > 0
    assert report["ocr_quality"]["cell_f1"]["mean"] == 0
    assert engine.closed


def test_quality_gate_requires_real_ocr_run(capsys) -> None:
    from ocrrag_eval.cli import main

    assert main(["formats", "--corpus", str(CORPUS), "--max-cer", "0"]) == 2
    assert "require --ocr-plugin" in capsys.readouterr().err


def test_unknown_ocr_plugin_is_reported_cleanly(monkeypatch, capsys) -> None:
    from ocrrag_core import Registry
    from ocrrag_eval.cli import main

    monkeypatch.setattr(Registry, "load", lambda self: 0)
    assert main(["formats", "--corpus", str(CORPUS), "--ocr-plugin", "missing"]) == 2
    assert "not registered" in capsys.readouterr().err


def test_ocr_table_markup_does_not_inflate_text_error_but_bbox_still_penalized() -> None:
    table = TableData(rows=(TableRow(cells=(TableCell(text="PNG ALPHA SCAN"),)),))
    page = Page(
        index=0,
        width=240,
        height=120,
        blocks=(
            Block(
                id="b",
                type="table",
                text="<table><tr><td>PNG ALPHA SCAN</td></tr></table>",
                tables=(table,),
                bbox=BBox(x0=0, y0=0, x1=239.76, y1=119.88),
            ),
        ),
    )
    doc = Document(id="x", source="x", content_hash="x", pages=(page,))
    result = score_quality(
        doc,
        [{"text": "PNG ALPHA SCAN", "types": ["text"], "boxes": [[0.1, 0.25, 0.45, 0.3166666667]]}],
    )
    assert result["cer"]["mean"] == 0
    assert result["wer"]["mean"] == 0
    assert result["block_type_f1"]["mean"] == 0
    assert result["bbox_iou"]["mean"] == pytest.approx(0.0233800701)


def test_text_scoring_preserves_surrounding_text_and_real_errors() -> None:
    table = TableData(rows=(TableRow(cells=(TableCell(text="A & B"), TableCell(text="wrong"))),))
    page = Page(
        index=0,
        blocks=(
            Block(id="a", text="Introduction"),
            Block(
                id="t",
                type="table",
                text="prefix <table><tr><td>A &amp; B</td><td>wrong</td></tr></table> suffix",
                tables=(table,),
            ),
            Block(id="c", text="Conclusion"),
        ),
    )
    doc = Document(id="x", source="x", content_hash="x", pages=(page,))
    reference = [{"text": "Introduction prefix A & B right suffix Conclusion"}]
    result = score_quality(doc, reference)
    assert result["cer"]["mean"] > 0
    assert result["wer"]["mean"] == pytest.approx(1 / 8)


def test_text_scoring_does_not_hide_unstructured_or_malformed_output() -> None:
    table = TableData(rows=(TableRow(cells=(TableCell(text="A"),)),))
    for block in (
        Block(id="x", type="table", text="<table><tr><td>A</td></tr></table>"),
        Block(id="x", type="table", text="<table><tr><td>A", tables=(table,)),
        Block(id="x", type="text", text="literal <table>example</table>"),
    ):
        doc = Document(
            id="x", source="x", content_hash="x", pages=(Page(index=0, blocks=(block,)),)
        )
        assert score_quality(doc, [{"text": "A"}])["cer"]["mean"] > 0


def test_table_html_counts_duplicate_extra_and_missing_text() -> None:
    table = TableData(rows=(TableRow(cells=(TableCell(text="A"), TableCell(text="A"))),))
    block = Block(
        id="t",
        type="table",
        tables=(table,),
        text="<table><tr><td>A</td><td>A</td></tr></table>",
    )
    doc = Document(id="x", source="x", content_hash="x", pages=(Page(index=0, blocks=(block,)),))
    assert score_quality(doc, [{"text": "A A"}])["cer"]["mean"] == 0
    assert score_quality(doc, [{"text": "A"}])["cer"]["mean"] > 0
    assert score_quality(doc, [{"text": "A B"}])["wer"]["mean"] == 0.5


def test_type_f1_penalizes_missing_and_extra_blocks() -> None:
    page = Page(
        index=0,
        blocks=(Block(id="a", type="text", text="x"), Block(id="b", type="table", text="y")),
    )
    doc = Document(id="x", source="x", content_hash="x", pages=(page,))
    assert score_quality(doc, [{"types": ["text"]}])["block_type_f1"]["mean"] == pytest.approx(
        2 / 3
    )
    assert score_quality(doc, [{"types": ["text", "text", "table"]}])["block_type_f1"][
        "mean"
    ] == pytest.approx(4 / 5)
    assert score_quality(doc, [{}])["block_type_f1"] == {"mean": None, "pages": 0}
