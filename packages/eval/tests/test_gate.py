"""The gate itself: the smoke pipeline reproduces the committed baseline, and a drop fails.

This is the test that makes `make eval` trustworthy: it drives exactly the code path the
command uses, on the recorded corpus in `data/`, with no model and no database.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ocrrag_eval import (
    AnswerRecord,
    Dataset,
    Prediction,
    Question,
    compare,
    load_snapshot,
    run_eval,
    write_dataset,
    write_predictions,
    write_snapshot,
)
from ocrrag_eval.cli import main

ROOT = Path(__file__).parents[3]
SPEC = ROOT / "configs/experiments/smoke.yaml"
DATA = Path(__file__).parent / "data"
BASELINE = DATA / "eval-baseline.json"
SPANS_PER_DOCUMENT = 10


async def test_smoke_run_reproduces_the_committed_baseline() -> None:
    result = await run_eval(
        spec_path=SPEC,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=SPANS_PER_DOCUMENT,
    )

    baseline = load_snapshot(BASELINE)
    assert compare(baseline, result.snapshot) == ()
    assert result.documents >= 2, "the corpus must be more than one document"
    assert result.chunks > len(result.dataset.questions) // 10
    assert result.snapshot.k == 40
    assert result.snapshot.questions == len(result.dataset.questions)


async def test_the_smoke_run_is_deterministic() -> None:
    again = await run_eval(spec_path=SPEC, corpus_path=DATA, smoke=True, spans_per_document=1)
    twice = await run_eval(spec_path=SPEC, corpus_path=DATA, smoke=True, spans_per_document=1)
    assert again.snapshot.scores == twice.snapshot.scores
    assert again.snapshot.queries_sha == twice.snapshot.queries_sha


async def test_retrieval_is_not_trivially_perfect_on_the_ci_corpus() -> None:
    """A corridor: 1.0 would mean the questions leak the answer, 0.0 means the run is broken."""
    result = await run_eval(
        spec_path=SPEC,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=SPANS_PER_DOCUMENT,
    )
    assert 0.3 <= result.metrics["recall@10"] <= 0.99


async def test_chunk_overrides_get_their_own_namespace() -> None:
    """Two overlap values must never share a store namespace: a re-chunk is a new index."""
    base = await run_eval(
        spec_path=SPEC, corpus_path=DATA, smoke=True, spans_per_document=1, limit=1
    )
    narrow = await run_eval(
        spec_path=SPEC,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=1,
        limit=1,
        overlap=60,
    )

    assert narrow.snapshot.namespace != base.snapshot.namespace
    assert narrow.snapshot.questions >= 1


async def test_strict_parse_gets_its_own_namespace() -> None:
    """Parser mode is stage config: measuring it must not write into the tolerant index."""
    base = await run_eval(
        spec_path=SPEC, corpus_path=DATA, smoke=True, spans_per_document=1, limit=1
    )
    strict = await run_eval(
        spec_path=SPEC,
        corpus_path=DATA,
        smoke=True,
        spans_per_document=1,
        limit=1,
        strict_parse=True,
    )

    assert strict.snapshot.namespace != base.snapshot.namespace
    # The CI corpus has no malformed page: both modes must produce the same chunks.
    assert strict.chunks == base.chunks
    assert strict.skipped_pages == base.skipped_pages == 0
    assert strict.dropped_blocks == base.dropped_blocks == 0


async def test_limit_keeps_the_first_documents_only() -> None:
    result = await run_eval(
        spec_path=SPEC, corpus_path=DATA, smoke=True, spans_per_document=1, limit=1
    )
    assert result.documents == 1


def test_gate_passes_on_an_identical_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    current = tmp_path / "current.json"
    write_snapshot(current, load_snapshot(BASELINE))

    assert main(["gate", "--baseline", str(BASELINE), "--current", str(current)]) == 0
    assert "no regression" in capsys.readouterr().out


def test_gate_fails_when_a_metric_drops_beyond_tolerance(tmp_path: Path) -> None:
    baseline = load_snapshot(BASELINE)
    scores = tuple(
        score.model_copy(update={"value": score.value - 0.05})
        if score.name == "recall@10"
        else score
        for score in baseline.scores
    )
    regressed = tmp_path / "regressed.json"
    write_snapshot(regressed, baseline.model_copy(update={"scores": scores}))

    (regression,) = compare(baseline, load_snapshot(regressed))
    assert regression.metric == "recall@10"
    assert regression.drop == pytest.approx(0.05)
    assert main(["gate", "--baseline", str(BASELINE), "--current", str(regressed)]) == 2


def test_gate_refuses_a_regenerated_question_set(tmp_path: Path) -> None:
    baseline = load_snapshot(BASELINE)
    changed = tmp_path / "changed.json"
    write_snapshot(changed, baseline.model_copy(update={"queries_sha": "other"}))

    assert main(["gate", "--baseline", str(BASELINE), "--current", str(changed)]) == 2


def test_run_writes_a_snapshot_and_reports_counts(tmp_path: Path) -> None:
    out = tmp_path / "snapshot.json"
    code = main(
        [
            "run",
            "--spec",
            str(SPEC),
            "--corpus",
            str(DATA),
            "--smoke",
            "--spans-per-document",
            "1",
            "--limit",
            "1",
            "--out",
            str(out),
        ]
    )

    assert code == 0
    written = load_snapshot(out)
    assert written.questions >= 1
    assert {score.name for score in written.scores} == {
        score.name for score in load_snapshot(BASELINE).scores
    }
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == written.version


def test_score_rescores_a_recorded_run_without_a_pipeline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The recorded live run is reproducible and gateable: no model, no database."""
    dataset = Dataset(
        name="recorded",
        questions=(
            Question(
                id="q1",
                query="какой срок оплаты",
                relevant_chunk_ids=("c1",),
                relevant_doc_ids=("d1",),
                reference_answer="30 дней",
            ),
            Question(id="r1", query="вопрос вне корпуса", must_refuse=True),
        ),
    )
    predictions = (
        Prediction(
            id="q1",
            chunk_ids=("c1",),
            answer=AnswerRecord(text="30 дней", citations=("c1",), refused=False),
        ),
        Prediction(
            id="r1",
            chunk_ids=(),
            answer=AnswerRecord(text="в документах нет ответа", refused=True),
        ),
    )
    dataset_path = tmp_path / "dataset.jsonl"
    predictions_path = tmp_path / "predictions.jsonl"
    out = tmp_path / "snapshot.json"
    write_dataset(dataset_path, dataset)
    write_predictions(predictions_path, predictions)

    code = main(
        [
            "score",
            "--dataset",
            str(dataset_path),
            "--predictions",
            str(predictions_path),
            "--out",
            str(out),
            "--namespace",
            "ns",
            "--k",
            "40",
        ]
    )

    assert code == 0
    assert json.loads(capsys.readouterr().out)["answer_metrics"]["token_f1"] == 1.0
    snapshot = load_snapshot(out)
    assert {score.name for score in snapshot.answer_scores} == {
        "citation_precision",
        "citation_recall",
        "exact_match",
        "refusal_correct",
        "token_f1",
    }
    assert snapshot.scores, "retrieval metrics are rescored from the recorded chunk ids"


def test_score_refuses_a_prediction_set_for_another_dataset(tmp_path: Path) -> None:
    dataset = Dataset(
        name="recorded",
        questions=(
            Question(id="q1", query="?", relevant_chunk_ids=("c1",), relevant_doc_ids=("d1",)),
        ),
    )
    dataset_path = tmp_path / "dataset.jsonl"
    predictions_path = tmp_path / "predictions.jsonl"
    write_dataset(dataset_path, dataset)
    write_predictions(predictions_path, (Prediction(id="other", chunk_ids=()),))

    code = main(
        [
            "score",
            "--dataset",
            str(dataset_path),
            "--predictions",
            str(predictions_path),
            "--out",
            str(tmp_path / "snapshot.json"),
            "--namespace",
            "ns",
        ]
    )

    assert code == 2
