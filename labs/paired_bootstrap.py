"""Paired bootstrap over questions: a delta with a 95% CI instead of a point estimate.

Inputs are `--scores-out` JSONL files from `ocrrag_eval run`: one row per question, each
with a `values` map of metric name to score. Rows are paired by question id, so a question
counts only where both runs scored it (a refusal has no retrieval score in either).

Both runs must use the same question set and different configurations; the tool knows
nothing about pipelines and does not read snapshots.

Usage:
    uv run python labs/paired_bootstrap.py \
        --left /tmp/opencode/scores-dev-dense.jsonl \
        --right /tmp/opencode/scores-dev-hybrid-rerank.jsonl \
        --label "dev: dense -> hybrid+rerank"

    # the same numbers as JSON, for the experiment report
    uv run python labs/paired_bootstrap.py ... --json /tmp/opencode/bootstrap.json

The percentile interval is what the experiment reports use: 10 000 resamples, seed
20261029. P(delta>0) is the share of resamples above zero, not a p-value; with 25
questions it is a coarse signal, and the CI is the part that matters.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
from collections.abc import Sequence
from pathlib import Path
from typing import Any

METRICS = ("recall@10", "recall@40", "doc_recall@10", "mrr@10", "ndcg@10")


def load_scores(path: str | Path) -> dict[str, dict[str, float]]:
    text = Path(path).read_text(encoding="utf-8")
    rows = [json.loads(line) for line in text.splitlines() if line]
    return {row["id"]: row["values"] for row in rows}


def paired_deltas(
    left: dict[str, dict[str, float]],
    right: dict[str, dict[str, float]],
    metric: str,
) -> list[float]:
    ids = sorted(set(left) & set(right))
    missing = [
        identifier
        for identifier in ids
        if metric not in left[identifier] or metric not in right[identifier]
    ]
    if missing:
        raise SystemExit(f"metric {metric!r} missing for {missing[:3]}; check both files")
    return [right[identifier][metric] - left[identifier][metric] for identifier in ids]


def interval(values: Sequence[float], resamples: int, rng: random.Random) -> dict[str, Any]:
    means = sorted(
        statistics.fmean(values[rng.randrange(len(values))] for _ in range(len(values)))
        for _ in range(resamples)
    )
    return {
        "delta": statistics.fmean(values),
        "low": means[int(0.025 * resamples)],
        "high": means[int(0.975 * resamples) - 1],
        "share_positive": sum(1 for value in means if value > 0) / resamples,
        "better": sum(1 for value in values if value > 1e-9),
        "worse": sum(1 for value in values if value < -1e-9),
        "equal": sum(1 for value in values if abs(value) <= 1e-9),
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--left", required=True, help="scores JSONL of the baseline run")
    parser.add_argument("--right", required=True, help="scores JSONL of the candidate run")
    parser.add_argument("--metric", action="append", choices=METRICS, help="repeatable")
    parser.add_argument("--resamples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=20261029)
    parser.add_argument("--label", default="left -> right")
    parser.add_argument("--json", default="", help="write the rows as JSON to this path")
    args = parser.parse_args(argv)

    left = load_scores(args.left)
    right = load_scores(args.right)
    metrics = args.metric or list(METRICS)
    rng = random.Random(args.seed)
    rows = []
    print("| comparison | n | metric | delta | 95% CI | P(delta>0) | better/worse/equal |")
    print("| --- | ---: | --- | ---: | --- | ---: | --- |")
    for metric in metrics:
        values = paired_deltas(left, right, metric)
        stats = interval(values, args.resamples, rng)
        rows.append({"comparison": args.label, "metric": metric, "questions": len(values), **stats})
        print(
            f"| {args.label} | {len(values)} | {metric} | {stats['delta']:+.4f} "
            f"| [{stats['low']:+.4f}, {stats['high']:+.4f}] | {stats['share_positive']:.3f} "
            f"| {stats['better']}/{stats['worse']}/{stats['equal']} |"
        )
    if args.json:
        target = Path(args.json)
        target.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nwritten: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
