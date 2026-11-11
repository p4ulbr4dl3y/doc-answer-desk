"""Regression gate over the multi-format golden corpus (`data/golden/formats/`)."""

from __future__ import annotations

import json
from pathlib import Path

from ocrrag_eval.cli import main
from ocrrag_eval.formats import evaluate_format_corpus

GOLDEN_FORMATS = Path(__file__).resolve().parents[3] / "data" / "golden" / "formats"


def test_golden_format_corpus_passes_all_cases() -> None:
    summary = evaluate_format_corpus(GOLDEN_FORMATS)
    assert summary.total_cases == 15
    assert summary.passed_cases == 15
    assert summary.sniff_accuracy == 1.0
    assert summary.mean_phrase_recall == 1.0
    assert summary.mean_block_type_recall == 1.0
    assert summary.table_accuracy == 1.0
    assert summary.title_accuracy == 1.0


def test_cli_formats_subcommand_writes_report(tmp_path: Path) -> None:
    out_file = tmp_path / "formats-report.json"
    rc = main(["formats", "--corpus", str(GOLDEN_FORMATS), "--out", str(out_file)])
    assert rc == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["passed_cases"] == payload["total_cases"] == 15
