"""Three models, the same questions, one table: what changed and how much of it is noise.

`deep_rollout_eval.py` answers "how good is this policy" one run at a time. This answers the only
question a decision turns on - "which of these three is better, and is the gap bigger than the
noise" - by reading several of its output files, aligning them by question id, and comparing on
the rows all of them actually contain. Two numbers side by side are not a comparison: the val
split holds 37 answerable rows, where a share near 0.5 has a 95% interval of plus or minus 16
points, so the difference is printed with a paired bootstrap interval and marked as noise when
the interval crosses zero.

    python labs/deep_stand_compare.py /tmp/eval-q4km/base.jsonl /tmp/eval-q4km/v11.jsonl \
        /tmp/eval-q4km/v2.jsonl

The first file is the baseline: every other model is compared against it, not against zero.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
import statistics
from typing import Any

# Counted per row, in the direction a reader cares about: `over_decline` and `figures_outside`
# are mistakes, everything else is a win. A metric that moves by one row on forty is not a
# finding, hence the interval next to every delta.
METRICS: dict[str, tuple[str, str]] = {
    "found_rate": ("нашёл факт на отвечаемом", "higher"),
    "refusal_right": ("отказ там, где корпуса нет", "higher"),
    "over_decline": ("отказ на отвечаемом (ошибка)", "lower"),
    "figures_outside": ("цифры вне окна (ошибка)", "lower"),
    "reward": ("награда сессии", "higher"),
}


def load(path: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Rows keyed by their id, because two runs on the same question must line up.

    `deep_rollout_eval` writes flat rows (`id`, `fact_elsewhere`, `found`); a dataset row
    keeps the same facts under `meta`. Both are read here, and a row without an id is
    skipped: aligning by question text merged two variants of one question into one.
    """
    rows: dict[str, dict[str, Any]] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        meta = row.get("meta") or {}
        key = str(row.get("id") or meta.get("id") or "")
        elsewhere = row.get("fact_elsewhere", meta.get("fact_elsewhere"))
        if not key or elsewhere is None:
            continue
        figures = row.get("figures_outside") or []
        rows[key] = {
            "fact_elsewhere": bool(elsewhere),
            "found": bool(row.get("found")),
            "refused": bool(row.get("refused")),
            "figures_outside": len(figures) if isinstance(figures, list) else int(figures),
            "reward": float(row.get("reward") or 0.0),
        }
    return rows


def value(row: dict[str, Any], metric: str) -> float:
    if metric == "found_rate":
        # A refusal that happens to quote the figure is not a found answer: on the stand one
        # row was paid as a hit while the text opened with "в найденных фрагментах нет данных".
        found = row["found"] and not row["refused"]
        return float(found) if row["fact_elsewhere"] else float("nan")
    if metric == "refusal_right":
        return 0.0 if row["fact_elsewhere"] else float(row["refused"])
    if metric == "over_decline":
        return float(row["refused"]) if row["fact_elsewhere"] else float("nan")
    if metric == "figures_outside":
        return float(row["figures_outside"])
    return row["reward"]


def mean(rows: list[dict[str, Any]], metric: str) -> tuple[float, int]:
    pairs = [value(row, metric) for row in rows]
    pairs = [value for value in pairs if value == value]
    if not pairs:
        return float("nan"), 0
    return statistics.mean(pairs), len(pairs)


def bootstrap(
    a: dict[str, dict[str, Any]], b: dict[str, dict[str, Any]], metric: str, ids: list[str]
) -> tuple[float, float, float]:
    """Paired delta `b - a` with a 95% interval from resampling the same questions."""
    deltas = [value(b[i], metric) - value(a[i], metric) for i in ids]
    deltas = [delta for delta in deltas if delta == delta]
    if not deltas:
        return float("nan"), float("nan"), float("nan")
    observed = statistics.mean(deltas)
    rng = random.Random(7)
    draws = []
    for _ in range(2000):
        sample = [deltas[rng.randrange(len(deltas))] for _ in deltas]
        draws.append(statistics.mean(sample))
    draws.sort()
    return observed, draws[int(0.025 * len(draws))], draws[int(0.975 * len(draws))]


def main() -> int:
    parser = argparse.ArgumentParser(prog="deep_stand_compare", description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", help="jsonl files, the first one is the baseline")
    parser.add_argument("--labels", default="", help="comma separated, same order as the files")
    args = parser.parse_args()

    paths = [pathlib.Path(path) for path in args.runs]
    labels = args.labels.split(",") if args.labels else [path.stem for path in paths]
    runs = [load(path) for path in paths]
    shared = sorted(set.intersection(*(set(run) for run in runs)))
    print(f"файлов {len(runs)}, общих строк {len(shared)}")

    header = f"{'метрика':28} " + " ".join(f"{label:>12}" for label in labels)
    print(header)
    for metric, (title, _) in METRICS.items():
        cells = []
        for run in runs:
            average, count = mean([run[i] for i in shared], metric)
            cells.append(f"{average:>8.3f}/{count:<3}")
        print(f"{title:28} " + " ".join(cells))

    print("\nпарные разницы к «" + labels[0] + "» (bootstrap 95%, 2000 пересборок):")
    verdicts = 0
    for index, label in enumerate(labels[1:], start=1):
        print(f"-- {label}")
        for metric, (title, direction) in METRICS.items():
            delta, low, high = bootstrap(runs[0], runs[index], metric, shared)
            if delta != delta:
                continue
            noise = low <= 0.0 <= high
            better = (delta > 0) if direction == "higher" else (delta < 0)
            verdict = "шум" if noise else ("лучше" if better else "хуже")
            if not noise:
                verdicts += 1
            print(f"   {title:28} {delta:+.3f}  [{low:+.3f}, {high:+.3f}]  {verdict}")
    print(f"\nразличимых изменений: {verdicts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
