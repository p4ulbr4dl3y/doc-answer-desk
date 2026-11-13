"""Merge sharded eval outputs back into dataset order.

The harness writes predictions in question order; sharding breaks that order, so the merge
restores it and refuses to write a partial run.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--prefix", required=True, help="runs/clean-s")
    parser.add_argument("--out-prefix", required=True, help="runs/clean")
    parser.add_argument("--shards", type=int, default=4)
    args = parser.parse_args()

    order = [row["id"] for row in read(Path(args.dataset))]
    rank = {qid: index for index, qid in enumerate(order)}
    merged: dict[str, list[dict]] = {"predictions": [], "scores": [], "answer-scores": []}
    for shard in range(args.shards):
        for kind, suffix in (
            ("predictions", "predictions.jsonl"),
            ("scores", "scores.jsonl"),
            ("answer-scores", "answer-scores.jsonl"),
        ):
            path = Path(f"{args.prefix}{shard}.{suffix}")
            if path.exists():
                merged[kind].extend(read(path))
    for kind, rows in merged.items():
        ids = [row["id"] for row in rows]
        if len(ids) != len(set(ids)):
            raise SystemExit(f"{kind}: duplicate ids after merge")
        # `scores` intentionally has no row for a must-refuse question; only the
        # prediction stream must cover the whole dataset.
        if kind == "predictions":
            missing = sorted(set(order) - set(ids))
            if missing:
                raise SystemExit(f"{kind}: {len(missing)} missing, first {missing[:5]}")
        rows.sort(key=lambda row: rank[row["id"]])
        out = Path(f"{args.out_prefix}.{kind}.jsonl")
        out.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
        )
        print(json.dumps({"kind": kind, "rows": len(rows), "out": str(out)}))


if __name__ == "__main__":
    main()
