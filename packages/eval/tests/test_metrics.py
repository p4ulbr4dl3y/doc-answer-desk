"""Metrics: alignment, refusal rows, and the arithmetic the gate compares."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from ocrrag_core import ConfigError
from ocrrag_eval import (
    ANSWER_METRICS,
    METRICS,
    AnswerRecord,
    Dataset,
    Prediction,
    Question,
    applicable_answer_metrics,
    evaluate,
    evaluate_answers,
    per_answer_scores,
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


# --- answer metrics ---------------------------------------------------------

ANSWER_QUESTIONS = (
    Question(
        id="a1",
        query="какой запас древесины",
        relevant_chunk_ids=("c1", "c2"),
        reference_answer="1.66 куб. м",
    ),
    Question(
        id="a2",
        query="какой срок оплаты",
        relevant_chunk_ids=("c3",),
        reference_answer="30 дней",
    ),
    Question(id="r1", query="вопрос вне корпуса", must_refuse=True),
)


def _answer(
    question_id: str,
    *,
    text: str = "",
    citations: tuple[str, ...] = (),
    refused: bool | None = None,
    chunks: tuple[str, ...] = (),
) -> Prediction:
    return Prediction(
        id=question_id,
        chunk_ids=chunks,
        answer=AnswerRecord(text=text, citations=citations, refused=refused),
    )


def test_citation_precision_and_recall_count_only_gold_chunks() -> None:
    predictions = (
        _answer("a1", citations=("c1", "c9")),
        _answer("a2", citations=("c3",)),
        _answer("r1"),
    )
    scores = evaluate_answers(
        predictions, ANSWER_QUESTIONS, names=["citation_precision", "citation_recall"]
    )

    # a1: 1 of 2 cited is gold; a2: 1 of 1; the refusal has no citation to judge.
    assert scores["citation_precision"] == pytest.approx(0.75)
    # a1: 1 of 2 gold; a2: 1 of 1; the refusal has no gold chunks.
    assert scores["citation_recall"] == pytest.approx(0.75)


def test_a_false_citation_on_a_refusal_scores_zero_not_one() -> None:
    """The case retrieval metrics cannot see: a refusal that cites something unrelated."""
    only_refusal = (
        _answer("a1", citations=("c1", "c2")),
        _answer("a2", citations=("c3",)),
        _answer("r1", citations=("c1",)),
    )
    scores = evaluate_answers(only_refusal, ANSWER_QUESTIONS, names=["citation_precision"])

    # a1 = 1.0, a2 = 1.0, r1 = 0.0 (any citation in a refusal is false by definition).
    assert scores["citation_precision"] == pytest.approx(2 / 3)


def test_refusal_correct_skips_unrecorded_flags() -> None:
    predictions = (
        _answer("a1", refused=None),
        _answer("a2", refused=True),
        _answer("r1", refused=True),
    )
    scores = evaluate_answers(predictions, ANSWER_QUESTIONS, names=["refusal_correct"])

    # a1 is not guessed; a2 refused an answerable question (wrong), r1 refused correctly.
    assert scores["refusal_correct"] == pytest.approx(0.5)


def test_refusal_correct_is_undefined_without_explicit_flags() -> None:
    predictions = tuple(_answer(question.id) for question in ANSWER_QUESTIONS)
    with pytest.raises(ConfigError, match="`refused` is None"):
        evaluate_answers(predictions, ANSWER_QUESTIONS, names=["refusal_correct"])


def test_token_f1_uses_token_multisets() -> None:
    predictions = (
        _answer("a1", text="1.66 куб"),
        _answer("a2", text="срок 30 дней"),
        _answer("r1"),
    )
    scores = evaluate_answers(predictions, ANSWER_QUESTIONS, names=["token_f1"])

    # a1: tokens {1,66,куб} vs {1,66,куб,м} -> 6/7; a2: {срок,30,дней} vs {30,дней} -> 4/5.
    assert scores["token_f1"] == pytest.approx(29 / 35)


def test_exact_match_ignores_case_punctuation_and_whitespace() -> None:
    predictions = (
        _answer("a1", text="1,66  КУБ М"),
        _answer("a2", text="30 дней."),
        _answer("r1"),
    )
    scores = evaluate_answers(predictions, ANSWER_QUESTIONS, names=["exact_match"])

    assert scores["exact_match"] == pytest.approx(1.0)


def test_answer_metrics_need_an_answer_run() -> None:
    with pytest.raises(ConfigError, match="retrieval-only run"):
        evaluate_answers(PREDICTIONS, QUESTIONS, names=["token_f1"])


def test_retrieval_and_answer_registries_do_not_mix() -> None:
    assert set(METRICS).isdisjoint(ANSWER_METRICS)
    with pytest.raises(ConfigError, match="unknown metrics"):
        evaluate(PREDICTIONS, QUESTIONS, names=["token_f1"])
    with pytest.raises(ConfigError, match="unknown metrics"):
        evaluate_answers(
            (_answer("q1"), _answer("q2"), _answer("q3")), QUESTIONS, names=["recall@10"]
        )


def test_answer_metric_without_a_denominator_is_an_error_not_zero() -> None:
    silent = tuple(_answer(question.id) for question in ANSWER_QUESTIONS)
    with pytest.raises(ConfigError, match="no answer carries a citation"):
        evaluate_answers(silent, ANSWER_QUESTIONS, names=["citation_precision"])
    with pytest.raises(ConfigError, match="no answer records whether it refused"):
        evaluate_answers(silent, ANSWER_QUESTIONS, names=["refusal_correct"])


def test_per_answer_rows_omit_undefined_metrics_and_average_to_the_aggregate() -> None:
    predictions = (
        _answer("a1", text="1.66 куб. м", citations=("c1",), refused=False),
        _answer("a2", text="30 дней", refused=None),
        _answer("r1", refused=True),
    )
    rows = per_answer_scores(predictions, ANSWER_QUESTIONS)

    assert [row.id for row in rows] == ["a1", "a2", "r1"]
    assert "citation_precision" not in rows[2].values, "an uncited refusal has no precision"
    aggregate = evaluate_answers(predictions, ANSWER_QUESTIONS)
    for name, value in aggregate.items():
        values = [row.values[name] for row in rows if name in row.values]
        assert sum(values) / len(values) == pytest.approx(value)


def test_answer_metric_registry_is_versioned_and_self_consistent() -> None:
    assert ANSWER_METRICS, "registry must not be empty"
    for name, metric in ANSWER_METRICS.items():
        assert metric.name == name
        assert metric.version >= 1
        assert callable(metric.fn)


def test_applicable_answer_metrics_lists_only_what_the_run_supports() -> None:
    predictions = (
        _answer("a1", text="1.66 куб. м", citations=("c1",)),
        _answer("a2", text="30 дней", citations=("c3",)),
        _answer("r1", text="нет ответа"),
    )

    names = applicable_answer_metrics(predictions, ANSWER_QUESTIONS)

    assert "refusal_correct" not in names, "no explicit flag, so the metric is not scorable"
    assert "citation_precision" in names
    assert "token_f1" in names
    assert set(names) <= set(ANSWER_METRICS)
