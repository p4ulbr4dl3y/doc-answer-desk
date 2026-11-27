"""Snapshot writing and the 2 pp gate: structural differences are errors, drops are results."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_core import ConfigError
from ocrrag_eval import (
    DROP_TOLERANCE,
    Dataset,
    MetricScore,
    Question,
    Snapshot,
    compare,
    load_snapshot,
    make_snapshot,
    write_snapshot,
)


def _dataset(*queries: str) -> Dataset:
    return Dataset(
        name="d",
        questions=tuple(
            Question(id=f"q{index}", query=query, relevant_chunk_ids=("c",))
            for index, query in enumerate(queries)
        ),
    )


def _snapshot(
    value: float = 0.8,
    *,
    version: str = "1",
    queries_sha: str = "sha",
    metric_version: int = 1,
    name: str = "recall@10",
) -> Snapshot:
    return Snapshot(
        version=version,
        dataset="d",
        queries_sha=queries_sha,
        namespace="ns",
        questions=2,
        k=40,
        scores=(MetricScore(name=name, version=metric_version, value=value),),
    )


def test_identical_snapshots_pass() -> None:
    assert compare(_snapshot(), _snapshot()) == ()


def test_a_drop_within_tolerance_passes() -> None:
    assert compare(_snapshot(0.8), _snapshot(0.8 - DROP_TOLERANCE)) == ()


def test_a_drop_beyond_tolerance_is_a_regression() -> None:
    (regression,) = compare(_snapshot(0.8), _snapshot(0.7799))
    assert regression.metric == "recall@10"
    assert regression.baseline == pytest.approx(0.8)
    assert regression.current == pytest.approx(0.7799)
    assert regression.drop == pytest.approx(0.0201)


def test_an_improvement_passes() -> None:
    assert compare(_snapshot(0.8), _snapshot(0.9)) == ()


def test_only_the_falling_metric_is_reported() -> None:
    baseline = _snapshot().model_copy(
        update={
            "scores": (
                MetricScore(name="recall@10", version=1, value=0.8),
                MetricScore(name="mrr@10", version=1, value=0.5),
            )
        }
    )
    current = baseline.model_copy(
        update={
            "scores": (
                MetricScore(name="recall@10", version=1, value=0.7),
                MetricScore(name="mrr@10", version=1, value=0.6),
            )
        }
    )

    (regression,) = compare(baseline, current)
    assert regression.metric == "recall@10"


def test_a_different_question_set_requires_a_new_baseline() -> None:
    with pytest.raises(ConfigError, match="question set changed"):
        compare(_snapshot(queries_sha="a"), _snapshot(queries_sha="b"))


def test_a_changed_metric_definition_requires_a_new_baseline() -> None:
    with pytest.raises(ConfigError, match="metric definitions changed"):
        compare(_snapshot(metric_version=1), _snapshot(metric_version=2))


def test_a_changed_metric_set_is_an_error() -> None:
    with pytest.raises(ConfigError, match="metric sets differ"):
        compare(_snapshot(), _snapshot(name="ndcg@10"))


def test_a_changed_snapshot_version_is_an_error() -> None:
    with pytest.raises(ConfigError, match="snapshot version"):
        compare(_snapshot(version="1"), _snapshot(version="2"))


def test_make_snapshot_records_identity_and_rounding() -> None:
    dataset = _dataset("первый", "второй")
    snapshot = make_snapshot(dataset=dataset, namespace="ns", k=40, metrics={"recall@10": 0.123456})

    assert snapshot.questions == 2
    assert snapshot.queries_sha
    assert snapshot.scores == (MetricScore(name="recall@10", version=1, value=0.1235),)


def test_make_snapshot_refuses_unknown_metrics() -> None:
    with pytest.raises(ConfigError, match="unknown metrics"):
        make_snapshot(dataset=_dataset("q"), namespace="ns", k=40, metrics={"bleu": 1.0})


def test_snapshot_round_trips_through_json(tmp_path: Path) -> None:
    snapshot = _snapshot()
    target = tmp_path / "snapshot.json"
    write_snapshot(target, snapshot)

    assert load_snapshot(target) == snapshot


def test_a_non_snapshot_file_is_a_configuration_error(tmp_path: Path) -> None:
    target = tmp_path / "bad.json"
    target.write_text('{"scores": []}', encoding="utf-8")

    with pytest.raises(ConfigError, match="not a snapshot"):
        load_snapshot(target)


# --- answer scores ----------------------------------------------------------


def _answered(**answer_values: float) -> Snapshot:
    base = _snapshot()
    return base.model_copy(
        update={
            "answer_scores": tuple(
                MetricScore(name=name, version=1, value=value)
                for name, value in answer_values.items()
            )
        }
    )


def test_make_snapshot_records_answer_metrics_with_their_own_versions() -> None:
    snapshot = make_snapshot(
        dataset=_dataset("q"),
        namespace="ns",
        k=40,
        metrics={"recall@10": 0.5},
        answer_metrics={"citation_precision": 0.123456},
    )

    assert snapshot.scores == (MetricScore(name="recall@10", version=1, value=0.5),)
    assert snapshot.answer_scores == (
        MetricScore(name="citation_precision", version=1, value=0.1235),
    )


def test_make_snapshot_refuses_unknown_answer_metrics() -> None:
    with pytest.raises(ConfigError, match="unknown answer metrics"):
        make_snapshot(
            dataset=_dataset("q"),
            namespace="ns",
            k=40,
            metrics={"recall@10": 1.0},
            answer_metrics={"bleu": 1.0},
        )


def test_an_answer_metric_drop_beyond_tolerance_is_a_regression() -> None:
    baseline = _answered(citation_precision=0.8)
    current = _answered(citation_precision=0.7)

    (regression,) = compare(baseline, current)
    assert regression.metric == "citation_precision"
    assert regression.drop == pytest.approx(0.1)


def test_an_answer_metric_drop_within_tolerance_passes() -> None:
    assert compare(_answered(citation_precision=0.8), _answered(citation_precision=0.79)) == ()


def test_a_changed_answer_metric_set_requires_a_new_baseline() -> None:
    with pytest.raises(ConfigError, match="answer metric sets differ"):
        compare(_answered(citation_precision=0.8), _answered(token_f1=0.8))


def test_a_retrieval_snapshot_does_not_gain_answer_scores(tmp_path: Path) -> None:
    target = tmp_path / "retrieval.json"
    write_snapshot(target, _snapshot())

    payload = target.read_text(encoding="utf-8")
    assert "answer_scores" not in payload
    assert load_snapshot(target).answer_scores == ()


def test_an_answer_snapshot_keeps_answer_scores(tmp_path: Path) -> None:
    target = tmp_path / "answers.json"
    write_snapshot(target, _answered(token_f1=0.5))

    round_tripped = load_snapshot(target)
    assert round_tripped.answer_scores == (MetricScore(name="token_f1", version=1, value=0.5),)
