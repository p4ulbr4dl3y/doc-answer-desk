"""Category slices of the eval `recall@10` scores, with bootstrap lower bounds."""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path


def ci(values: list[float], seed: int = 7) -> tuple[float, float, float]:
    mean = statistics.fmean(values)
    if len(values) < 2:
        return mean, mean, mean
    rng = random.Random(seed)
    draws = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(4000))
    return mean, draws[int(0.025 * len(draws))], draws[int(0.975 * len(draws))]


def category(row: dict) -> str:
    evidence = row.get("evidence") or []
    return evidence[0]["document_id"].split("__")[0] if evidence else "refusal"


def group(rows: list[dict], key) -> list[dict]:
    buckets: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        buckets[key(row)].append(row["value"])
    out = []
    for name, values in sorted(buckets.items()):
        mean, lo, hi = ci(values)
        out.append(
            {
                "group": name,
                "n": len(values),
                "mean": mean,
                "lo": lo,
                "hi": hi,
                "small_n": len(values) < 30,
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--scores", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    dataset = {
        row["id"]: row
        for row in map(json.loads, Path(args.dataset).read_text(encoding="utf-8").splitlines())
    }
    rows = []
    for line in Path(args.scores).read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        record = json.loads(line)
        row = dataset[record["id"]]
        rows.append(
            {
                "id": record["id"],
                "type": record.get("type") or row.get("type") or "",
                "split": record.get("split") or row.get("split") or "",
                "category": category(row),
                "value": float(record["values"]["recall@10"]),
            }
        )
    overall = ci([row["value"] for row in rows])
    report = {
        "questions": len(rows),
        "recall@10": {"mean": overall[0], "lo": overall[1], "hi": overall[2]},
        "by_category": group(rows, lambda row: row["category"]),
        "by_type": group(rows, lambda row: row["type"]),
        "by_split": group(rows, lambda row: row["split"]),
        "gate": {
            "overall_lower_ge_090": overall[1] >= 0.90,
            "worst_category_n30_lower_ge_080": all(
                item["lo"] >= 0.80
                for item in group(rows, lambda row: row["category"])
                if item["n"] >= 30
            ),
        },
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "overall": report["recall@10"],
                "gate": report["gate"],
                "categories": len(report["by_category"]),
            }
        )
    )


if __name__ == "__main__":
    main()
