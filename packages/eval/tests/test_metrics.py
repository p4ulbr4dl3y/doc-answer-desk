"""Metrics: alignment, refusal rows, and the arithmetic the gate compares."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from ocrrag_core import ConfigError
from ocrrag_eval import (
    METRICS,
    Dataset,
    Prediction,
    Question,
    evaluate,
    per_question_scores,
    write_question_scores,
)

QUESTIONS = (
    Question(
        id="q1",
        query="сколько страниц",
        relevant_chunk_ids=("a", "b"),
        relevant_doc_ids=("d1",),
    ),
    Question(id="q2", query="какой срок", relevant_chunk_ids=("d",), relevant_doc_ids=("d3",)),
    Question(id="q3", query="вопрос вне корпуса", must_refuse=True),
)

PREDICTIONS = (
    Prediction(id="q1", chunk_ids=("x", "a", "c", "b"), document_ids=("d1", "d2")),
    Prediction(id="q2", chunk_ids=("e", "f"), document_ids=("d2",)),
    Prediction(id="q3", chunk_ids=("x",), document_ids=("d1",)),
)


def _dataset() -> Dataset:
    return Dataset(name="metrics", questions=QUESTIONS)


def test_recall_counts_only_relevant_rows() -> None:
    scores = evaluate(PREDICTIONS, QUESTIONS, names=["recall@10"])
    assert scores["recall@10"] == pytest.approx(0.5)


def test_recall_at_40_sees_the_same_lists() -> None:
    scores = evaluate(PREDICTIONS, QUESTIONS, names=["recall@40"])
    assert scores["recall@40"] == pytest.approx(0.5)


def test_mrr_uses_the_first_hit() -> None:
    scores = evaluate(PREDICTIONS, QUESTIONS, names=["mrr@10"])
    assert scores["mrr@10"] == pytest.approx(0.25)


def test_ndcg_discounts_by_rank() -> None:
    dcg = 1 / math.log2(3) + 1 / math.log2(5)
    idcg = 1 / math.log2(2) + 1 / math.log2(3)
    scores = evaluate(PREDICTIONS, QUESTIONS, names=["ndcg@10"])
    assert scores["ndcg@10"] == pytest.approx(dcg / idcg / 2)


def test_document_recall_uses_document_ids() -> None:
    scores = evaluate(PREDICTIONS, QUESTIONS, names=["doc_recall@10"])
    assert scores["doc_recall@10"] == pytest.approx(0.5)


def test_refusal_rows_do_not_drag_retrieval_metrics() -> None:
    without_refusal = Dataset(name="x", questions=QUESTIONS[:2])
    full = evaluate(PREDICTIONS, QUESTIONS, names=["recall@10"])
    partial = evaluate(PREDICTIONS[:2], without_refusal.questions, names=["recall@10"])
    assert full == partial


def test_retrieval_metric_without_any_relevance_is_undefined() -> None:
    dataset = Dataset(name="x", questions=(Question(id="q", query="?", must_refuse=True),))
    with pytest.raises(ConfigError, match="no question carries relevance"):
        evaluate((Prediction(id="q", chunk_ids=()),), dataset.questions, names=["recall@10"])


def test_missing_prediction_is_a_configuration_error() -> None:
    with pytest.raises(ConfigError, match="missing=\\['q3'\\]"):
        evaluate(PREDICTIONS[:2], QUESTIONS, names=["recall@10"])


def test_extra_prediction_is_a_configuration_error() -> None:
    extra = (*PREDICTIONS, Prediction(id="q4", chunk_ids=()))
    with pytest.raises(ConfigError, match="extra=\\['q4'\\]"):
        evaluate(extra, QUESTIONS, names=["recall@10"])


def test_duplicate_prediction_is_refused() -> None:
    with pytest.raises(ConfigError, match="duplicate prediction"):
        evaluate((PREDICTIONS[0], PREDICTIONS[0], PREDICTIONS[1], PREDICTIONS[2]), QUESTIONS)


def test_unknown_metric_lists_the_known_ones() -> None:
    with pytest.raises(ConfigError, match="unknown metrics"):
        evaluate(PREDICTIONS, QUESTIONS, names=["bleu"])


def test_metric_registry_is_versioned_and_self_consistent() -> None:
    assert METRICS, "registry must not be empty"
    for name, metric in METRICS.items():
        assert metric.name == name
        assert metric.version >= 1
        assert callable(metric.fn)


def test_dataset_helper_is_stable() -> None:
    assert _dataset().questions == QUESTIONS


def test_per_question_rows_average_to_the_aggregate() -> None:
    rows = per_question_scores(PREDICTIONS, QUESTIONS)

    assert [row.id for row in rows] == ["q1", "q2"], "a refusal has no retrieval score"
    aggregate = evaluate(PREDICTIONS, QUESTIONS)
    for name, value in aggregate.items():
        assert sum(row.values[name] for row in rows) / len(rows) == pytest.approx(value)


def test_per_question_scores_round_trip_through_jsonl(tmp_path: Path) -> None:
    rows = per_question_scores(PREDICTIONS, QUESTIONS)
    target = tmp_path / "scores.jsonl"

    write_question_scores(target, rows)

    loaded = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert [row["id"] for row in loaded] == ["q1", "q2"]
    assert loaded[0]["values"]["recall@10"] == pytest.approx(1.0)
