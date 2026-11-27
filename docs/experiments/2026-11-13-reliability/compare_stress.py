"""Paired comparison of a stress run against the clean baseline.

Questions keep their base id as a prefix (`rv2-001-typo`), so the comparison is
question-for-question: no aggregate is compared across different samples.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Callable

SUFFIXES = ("-typo", "-order")


def load(path: str) -> dict[str, dict]:
    return {
        row["id"]: row
        for row in (
            json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line
        )
    }


def ci(values: list[float], seed: int = 11) -> tuple[float, float, float]:
    mean = statistics.fmean(values)
    if len(values) < 2:
        return (mean, mean, mean)
    rng = random.Random(seed)
    samples = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(4000))
    return (mean, samples[int(0.025 * len(samples))], samples[int(0.975 * len(samples))])


def label(row: dict, key: str) -> str:
    if key == "type":
        return row.get("type") or ""
    evidence = row.get("evidence") or []
    return evidence[0]["document_id"].split("__")[0] if evidence else row.get("type") or ""


def summarize(rows: list[tuple[dict, dict]], key: str) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row, values in rows:
        groups[label(row, key)].append(values)
    out = []
    for group, items in sorted(groups.items()):
        record = {"group": group, "n": len(items)}
        for metric in sorted({name for item in items for name in item}):
            vals = [item[metric] for item in items if metric in item]
            if not vals:
                continue
            mean, lo, hi = ci(vals)
            record[metric] = {"mean": mean, "lo": lo, "hi": hi, "n": len(vals)}
        out.append(record)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, help="clean.scores.jsonl")
    parser.add_argument("--stress", required=True, help="stress.scores.jsonl")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    base = load(args.base)
    stress = load(args.stress)
    questions = {
        row["id"]: row
        for row in (
            json.loads(line)
            for line in Path(args.dataset).read_text(encoding="utf-8").splitlines()
            if line
        )
    }
    paired: list[tuple[dict, dict]] = []
    per_variant: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    for sid, row in stress.items():
        suffix = next((s for s in SUFFIXES if sid.endswith(s)), None)
        if suffix is None:
            continue
        bid = sid[: -len(suffix)]
        if bid not in base or sid not in questions:
            continue
        values = {}
        for metric, value in (row.get("values") or {}).items():
            baseline = (base[bid].get("values") or {}).get(metric)
            if baseline is not None:
                values[metric] = float(value) - float(baseline)
        if values:
            paired.append((questions[sid], values))
            per_variant[suffix.lstrip("-")].append((questions[sid], values))
    report = {
        "base": args.base,
        "stress": args.stress,
        "paired": len(paired),
        "overall": summarize(paired, "type"),
        "by_type": summarize(paired, "type"),
        "by_category": summarize(paired, "category"),
        "by_variant": {name: summarize(rows, "type") for name, rows in sorted(per_variant.items())},
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out": args.out, "paired": len(paired)}))


if __name__ == "__main__":
    main()
