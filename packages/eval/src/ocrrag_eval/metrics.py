"""Metric registry: the only definition of "worse", versioned per metric.

Every metric takes the same arguments, so a dataset can be scored by any subset without
adapters. Retrieval metrics skip `must_refuse` rows: those carry no relevance by design and
belong to the answer metrics that arrive with an answerer.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from ocrrag_core import ConfigError, Spec
from ocrrag_core.eval import ndcg_at_k, recall_at_k, reciprocal_rank

from .dataset import Prediction, Question

MetricFn = Callable[[Sequence[Prediction], Sequence[Question]], float]


@dataclass(frozen=True, slots=True)
class Metric:
    """`version` changes only when the definition changes, which invalidates a baseline."""

    name: str
    version: int
    fn: MetricFn


class QuestionScore(Spec):
    """One question scored by every metric; the aggregate is the mean of these rows."""

    id: str
    type: str = ""
    split: str = ""
    values: dict[str, float]


def per_question_scores(
    predictions: Sequence[Prediction],
    questions: Sequence[Question],
    names: Sequence[str] | None = None,
) -> tuple[QuestionScore, ...]:
    """Score each scorable question on its own slice.

    Paired comparisons (bootstrap over questions) need the rows, not the mean: a change can
    move ten questions up and ten down while the aggregate stays flat. `must_refuse` rows
    carry no relevance, so retrieval metrics have no row for them.
    """
    wanted = tuple(names) if names is not None else tuple(METRICS)
    unknown = [name for name in wanted if name not in METRICS]
    if unknown:
        raise ConfigError(f"unknown metrics {unknown}; known: {sorted(METRICS)}")
    scored: list[QuestionScore] = []
    for prediction, question in _align(predictions, questions):
        if not question.relevant_chunk_ids and not question.relevant_doc_ids:
            continue
        values = {name: METRICS[name].fn([prediction], [question]) for name in wanted}
        scored.append(
            QuestionScore(
                id=question.id,
                type=question.type,
                split=question.split,
                values=values,
            )
        )
    return tuple(scored)


def write_question_scores(path: str | Path, scores: Sequence[QuestionScore]) -> None:
    """JSONL, one question per line: the input of a paired bootstrap, not of the gate."""
    rows = [json.dumps(score.model_dump(mode="json"), ensure_ascii=False) for score in scores]
    Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


def evaluate(
    predictions: Sequence[Prediction],
    questions: Sequence[Question],
    names: Sequence[str] | None = None,
) -> dict[str, float]:
    """Score predictions against the dataset; unknown names are a configuration error."""
    wanted = tuple(names) if names is not None else tuple(METRICS)
    unknown = [name for name in wanted if name not in METRICS]
    if unknown:
        raise ConfigError(f"unknown metrics {unknown}; known: {sorted(METRICS)}")
    aligned = _align(predictions, questions)
    rows = [prediction for prediction, _ in aligned]
    gold = [question for _, question in aligned]
    return {name: METRICS[name].fn(rows, gold) for name in wanted}


def _align(
    predictions: Sequence[Prediction], questions: Sequence[Question]
) -> list[tuple[Prediction, Question]]:
    by_id: dict[str, Prediction] = {}
    for prediction in predictions:
        if prediction.id in by_id:
            raise ConfigError(f"duplicate prediction for question {prediction.id!r}")
        by_id[prediction.id] = prediction
    expected = [question.id for question in questions]
    if sorted(by_id) != sorted(expected):
        missing = sorted(set(expected) - set(by_id))
        extra = sorted(set(by_id) - set(expected))
        raise ConfigError(f"predictions do not match the dataset: missing={missing} extra={extra}")
    return [(by_id[question.id], question) for question in questions]


def _applicable(
    predictions: Sequence[Prediction],
    questions: Sequence[Question],
    *,
    chunk_level: bool = True,
) -> list[tuple[Prediction, Question]]:
    pairs: list[tuple[Prediction, Question]] = []
    for prediction, question in zip(predictions, questions, strict=True):
        relevant = question.relevant_chunk_ids if chunk_level else question.relevant_doc_ids
        if relevant:
            pairs.append((prediction, question))
    if not pairs:
        raise ConfigError("metric is undefined: no question carries relevance at this level")
    return pairs


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _chunk_recall(k: int) -> MetricFn:
    def fn(predictions: Sequence[Prediction], questions: Sequence[Question]) -> float:
        pairs = _applicable(predictions, questions)
        return _mean(
            [
                recall_at_k(prediction.chunk_ids, question.relevant_chunk_ids, k)
                for prediction, question in pairs
            ]
        )

    return fn


def _doc_recall(k: int) -> MetricFn:
    def fn(predictions: Sequence[Prediction], questions: Sequence[Question]) -> float:
        pairs = _applicable(predictions, questions, chunk_level=False)
        return _mean(
            [
                recall_at_k(prediction.document_ids, question.relevant_doc_ids, k)
                for prediction, question in pairs
            ]
        )

    return fn


def _mrr(k: int) -> MetricFn:
    def fn(predictions: Sequence[Prediction], questions: Sequence[Question]) -> float:
        pairs = _applicable(predictions, questions)
        return _mean(
            [
                reciprocal_rank(prediction.chunk_ids[:k], question.relevant_chunk_ids)
                for prediction, question in pairs
            ]
        )

    return fn


def _ndcg(k: int) -> MetricFn:
    def fn(predictions: Sequence[Prediction], questions: Sequence[Question]) -> float:
        pairs = _applicable(predictions, questions)
        return _mean(
            [
                ndcg_at_k(
                    {chunk_id: 1.0 for chunk_id in question.relevant_chunk_ids},
                    prediction.chunk_ids,
                    k,
                )
                for prediction, question in pairs
            ]
        )

    return fn


METRICS: Mapping[str, Metric] = MappingProxyType(
    {
        "recall@10": Metric("recall@10", 1, _chunk_recall(10)),
        "recall@40": Metric("recall@40", 1, _chunk_recall(40)),
        "doc_recall@10": Metric("doc_recall@10", 1, _doc_recall(10)),
        "mrr@10": Metric("mrr@10", 1, _mrr(10)),
        "ndcg@10": Metric("ndcg@10", 1, _ndcg(10)),
    }
)
