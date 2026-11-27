"""Regression gate over the multi-format golden corpus (`data/golden/formats/`)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

from ocrrag_eval.cli import main
from ocrrag_eval.formats import evaluate_format_corpus

GOLDEN_FORMATS = Path(__file__).resolve().parents[3] / "data" / "golden" / "formats"
SCRIPTS_DIR = Path(__file__).resolve().parents[3] / "scripts"


def _load_generator() -> Any:
    sys.path.insert(0, str(SCRIPTS_DIR))
    try:
        spec = importlib.util.spec_from_file_location(
            "make_format_golden_docs", SCRIPTS_DIR / "make_format_golden_docs.py"
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SCRIPTS_DIR))
    return module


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


def test_golden_corpus_generator_is_byte_deterministic(tmp_path: Path) -> None:
    gen = _load_generator()
    first = tmp_path / "first"
    second = tmp_path / "second"
    gen.build_all(first)
    gen.build_all(second)
    first_files = sorted(p.name for p in first.iterdir())
    assert first_files == sorted(p.name for p in second.iterdir())
    assert first_files, "generator produced no fixtures"
    for name in first_files:
        assert (first / name).read_bytes() == (second / name).read_bytes()
