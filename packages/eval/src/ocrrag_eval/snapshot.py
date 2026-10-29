"""Snapshots and the regression gate: a metric drop beyond tolerance blocks a change.

A snapshot is a small, diffable JSON file: question identity, pipeline namespace, and one
score per metric with its version. The version makes a definition change loud instead of
silently redefining the baseline.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from ocrrag_core import ConfigError, PermanentError, Spec
from pydantic import ValidationError

from .dataset import Dataset, queries_fingerprint
from .metrics import METRICS

SNAPSHOT_VERSION = "1"
# Conventions: recall@10 or citation precision down >2 pp is red. Fractions here, not percent.
DROP_TOLERANCE = 0.02


class MetricScore(Spec):
    name: str
    version: int
    value: float


class Snapshot(Spec):
    version: str = SNAPSHOT_VERSION
    dataset: str
    queries_sha: str
    namespace: str
    questions: int
    k: int
    scores: tuple[MetricScore, ...]


class Regression(Spec):
    metric: str
    baseline: float
    current: float
    drop: float


class EvalRegression(PermanentError):
    """A metric fell beyond the tolerance: the change is not mergeable without a decision."""

    def __init__(self, regressions: tuple[Regression, ...]) -> None:
        self.regressions = regressions
        described = ", ".join(
            f"{item.metric} {item.baseline:.4f} -> {item.current:.4f} (-{item.drop:.4f})"
            for item in regressions
        )
        super().__init__(f"eval regressions: {described}")


def make_snapshot(
    *,
    dataset: Dataset,
    namespace: str,
    k: int,
    metrics: Mapping[str, float],
) -> Snapshot:
    unknown = [name for name in metrics if name not in METRICS]
    if unknown:
        raise ConfigError(f"unknown metrics {unknown}; known: {sorted(METRICS)}")
    scores = tuple(
        MetricScore(name=name, version=METRICS[name].version, value=round(value, 4))
        for name, value in metrics.items()
    )
    return Snapshot(
        dataset=dataset.name,
        queries_sha=queries_fingerprint(dataset),
        namespace=namespace,
        questions=len(dataset.questions),
        k=k,
        scores=scores,
    )


def compare(
    baseline: Snapshot,
    current: Snapshot,
    *,
    tolerance: float = DROP_TOLERANCE,
) -> tuple[Regression, ...]:
    """Drops beyond `tolerance`; structural differences are errors, not regressions."""
    if baseline.version != current.version:
        raise ConfigError(
            f"snapshot version {baseline.version!r} != {current.version!r}: regenerate the baseline"
        )
    if baseline.queries_sha != current.queries_sha:
        raise ConfigError("question set changed: regenerate the baseline instead of comparing")
    expected = {score.name: score for score in baseline.scores}
    actual = {score.name: score for score in current.scores}
    if sorted(expected) != sorted(actual):
        raise ConfigError(
            f"metric sets differ: baseline {sorted(expected)}, current {sorted(actual)}"
        )
    changed = [name for name in expected if expected[name].version != actual[name].version]
    if changed:
        raise ConfigError(f"metric definitions changed {changed}: regenerate the baseline")
    return tuple(
        Regression(
            metric=name,
            baseline=expected[name].value,
            current=actual[name].value,
            drop=round(expected[name].value - actual[name].value, 6),
        )
        for name in sorted(expected)
        if actual[name].value < expected[name].value - tolerance
    )


def write_snapshot(path: str | Path, snapshot: Snapshot) -> None:
    Path(path).write_text(
        json.dumps(snapshot.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_snapshot(path: str | Path) -> Snapshot:
    file = Path(path)
    try:
        return Snapshot.model_validate_json(file.read_text(encoding="utf-8"))
    except ValidationError as exc:
        raise ConfigError(f"{file.name}: not a snapshot ({exc.errors()[0]['msg']})") from exc
