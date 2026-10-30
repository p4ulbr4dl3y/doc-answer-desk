"""Metric registries: the only definition of "worse", versioned per metric.

Every metric takes the same arguments, so a dataset can be scored by any subset without
adapters. Retrieval metrics skip `must_refuse` rows: those carry no relevance by design.
Answer metrics live in their own registry and score only predictions that carry an answer,
so a retrieval run never needs an answerer and its baseline never moves.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

from ocrrag_core import ConfigError, Spec
from ocrrag_core.eval import ndcg_at_k, recall_at_k, reciprocal_rank

from .dataset import AnswerRecord, Prediction, Question

MetricFn = Callable[[Sequence[Prediction], Sequence[Question]], float]


@dataclass(frozen=True, slots=True)
class Metric:
    """`version` changes only when the definition changes, which invalidates a baseline."""

    name: str
    version: int
    fn: MetricFn


class QuestionScore(Spec):
    """One question's metric values; the aggregate is the mean of these rows.

    `values` may hold a subset of the requested metrics: a metric whose denominator is empty
    for this row is omitted rather than zeroed, so the mean never counts a non-observation.
    """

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
    wanted = _wanted(names, METRICS)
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


def per_answer_scores(
    predictions: Sequence[Prediction],
    questions: Sequence[Question],
    names: Sequence[str] | None = None,
) -> tuple[QuestionScore, ...]:
    """Per-question answer rows: a metric with an empty denominator is omitted, not zeroed.

    A row may carry a subset of the requested metrics: an answer without citations has no
    citation precision, but its refusal flag is still judged. That keeps the aggregate a
    mean over exactly the rows where the metric is defined.
    """
    wanted = _wanted(names, ANSWER_METRICS)
    scored: list[QuestionScore] = []
    for prediction, question, answer in _answer_pairs(predictions, questions):
        values: dict[str, float] = {}
        for name in wanted:
            value = _ANSWER_VALUES[name](prediction, question, answer)
            if value is not None:
                values[name] = value
        if values:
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
    wanted = _wanted(names, METRICS)
    aligned = _align(predictions, questions)
    rows = [prediction for prediction, _ in aligned]
    gold = [question for _, question in aligned]
    return {name: METRICS[name].fn(rows, gold) for name in wanted}


def evaluate_answers(
    predictions: Sequence[Prediction],
    questions: Sequence[Question],
    names: Sequence[str] | None = None,
) -> dict[str, float]:
    """Score only predictions that carry an answer; a metric with no denominator is an error.

    Retrieval and answer metrics are separate registries on purpose: `make eval` on a
    retrieval-only run must not require answers, and an answer metric asked of a run that
    has none is a configuration error, not a silent zero. A caller scoring a live run picks
    its metric set with `applicable_answer_metrics` instead of asking for all of them.
    """
    wanted = _wanted(names, ANSWER_METRICS)
    pairs = _answer_pairs(predictions, questions)
    scores: dict[str, float] = {}
    for name in wanted:
        values = [
            value
            for prediction, question, answer in pairs
            if (value := _ANSWER_VALUES[name](prediction, question, answer)) is not None
        ]
        if not values:
            raise ConfigError(f"answer metric {name!r} is undefined: {_ANSWER_UNDEFINED[name]}")
        scores[name] = _mean(values)
    return scores


def applicable_answer_metrics(
    predictions: Sequence[Prediction], questions: Sequence[Question]
) -> tuple[str, ...]:
    """Answer metrics that have at least one row in this run, in registry order.

    A live answerer may not emit every signal (for example `refused` comes from an explicit
    attribute); scoring a run then reports the metrics it actually supports instead of
    failing on a signal the answerer never provided.
    """
    pairs = _answer_pairs(predictions, questions)
    return tuple(
        name
        for name, fn in _ANSWER_VALUES.items()
        if any(
            fn(prediction, question, answer) is not None for prediction, question, answer in pairs
        )
    )


def _wanted(names: Sequence[str] | None, registry: Mapping[str, Metric]) -> tuple[str, ...]:
    """Validated metric names: the registry decides what exists, the caller what is asked."""
    wanted = tuple(names) if names is not None else tuple(registry)
    unknown = [name for name in wanted if name not in registry]
    if unknown:
        raise ConfigError(f"unknown metrics {unknown}; known: {sorted(registry)}")
    return wanted


def _answer_pairs(
    predictions: Sequence[Prediction], questions: Sequence[Question]
) -> list[tuple[Prediction, Question, AnswerRecord]]:
    """Aligned rows that carry an answer; an answerless run is a configuration error."""
    pairs = [
        (prediction, question, prediction.answer)
        for prediction, question in _align(predictions, questions)
        if prediction.answer is not None
    ]
    if not pairs:
        raise ConfigError("no prediction carries an answer: this is a retrieval-only run")
    return pairs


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


# Answer metrics are a separate registry: a retrieval run still needs only `METRICS`, and
# `make eval` must not start demanding answers (or regenerate its baseline) when it does not
# have any. A metric whose denominator is empty raises instead of returning a quiet zero.
AnswerFn = Callable[[Prediction, Question, AnswerRecord], float | None]

_WORD = re.compile(r"\w+")
_ANSWER_PUNCTUATION = re.compile(r"[^\w\s]")

_ANSWER_UNDEFINED: Final[dict[str, str]] = {
    "citation_precision": "no answer carries a citation (an uncited refusal is not judged)",
    "citation_recall": "no answerable question carries relevant chunk ids",
    "refusal_correct": "no answer records whether it refused (`refused` is None)",
    "token_f1": "no question carries a reference answer",
    "exact_match": "no question carries a reference answer",
}


def _answer_citation_precision(
    prediction: Prediction, question: Question, answer: AnswerRecord
) -> float | None:
    """Share of cited chunks that support the answer; a refusal cites nothing to support.

    Any citation attached to a refusal is false by definition, so the score is `0`, not `1`:
    this is exactly the case the retrieval metrics could not see.
    """
    cited = set(answer.citations)
    if not cited:
        return None
    if question.must_refuse:
        return 0.0
    return len(cited & set(question.relevant_chunk_ids)) / len(cited)


def _answer_citation_recall(
    prediction: Prediction, question: Question, answer: AnswerRecord
) -> float | None:
    """Share of the gold chunks the answer cited; a refusal has no gold chunks to recall."""
    relevant = set(question.relevant_chunk_ids)
    if not relevant:
        return None
    return len(set(answer.citations) & relevant) / len(relevant)


def _answer_refusal_correct(
    prediction: Prediction, question: Question, answer: AnswerRecord
) -> float | None:
    """Did the answerer refuse exactly when the corpus had no answer? `None` is not guessed."""
    if answer.refused is None:
        return None
    return 1.0 if answer.refused == question.must_refuse else 0.0


def _answer_token_f1(
    prediction: Prediction, question: Question, answer: AnswerRecord
) -> float | None:
    """Multiset token F1 against the reference answer, the usual SQuAD-style measure."""
    if question.reference_answer is None:
        return None
    gold = _tokens(question.reference_answer)
    if not gold:
        return None
    predicted = _tokens(answer.text)
    if not predicted:
        return 0.0
    overlap = sum((Counter(predicted) & Counter(gold)).values())
    if not overlap:
        return 0.0
    precision = overlap / len(predicted)
    recall = overlap / len(gold)
    return 2 * precision * recall / (precision + recall)


def _answer_exact_match(
    prediction: Prediction, question: Question, answer: AnswerRecord
) -> float | None:
    """Normalised equality: case, punctuation and whitespace do not decide correctness."""
    if question.reference_answer is None:
        return None
    gold = _normalise_answer(question.reference_answer)
    if not gold:
        return None
    return 1.0 if _normalise_answer(answer.text) == gold else 0.0


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(text.casefold()))


def _normalise_answer(text: str) -> str:
    return " ".join(_ANSWER_PUNCTUATION.sub(" ", text.casefold()).split())


_ANSWER_VALUES: Mapping[str, AnswerFn] = MappingProxyType(
    {
        "citation_precision": _answer_citation_precision,
        "citation_recall": _answer_citation_recall,
        "refusal_correct": _answer_refusal_correct,
        "token_f1": _answer_token_f1,
        "exact_match": _answer_exact_match,
    }
)


def _answer_metric(name: str) -> MetricFn:
    def fn(predictions: Sequence[Prediction], questions: Sequence[Question]) -> float:
        return evaluate_answers(predictions, questions, names=[name])[name]

    return fn


ANSWER_METRICS: Mapping[str, Metric] = MappingProxyType(
    {name: Metric(name, 1, _answer_metric(name)) for name in _ANSWER_VALUES}
)
