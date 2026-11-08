"""Best-of-N on the reward: can the reward see the right answer at all?

Before any policy search (rejection sampling, GRPO) there is a cheaper question - *is the reward
able to tell the right slice from a neighbouring one when both are in front of it?* If eight
samples never contain the эталон, no amount of sampling will train towards it, and the fix belongs
in the data (hard-negative rows), not in the optimiser.

Samples come from repeated stands of the same set at `--temperature 0.7`; every sample row is
re-scored here with the reward in the tree, and the best-of-N row is the sample with the highest
total (ties: the earliest sample). The summary is printed for each N, so the curve - not one
lucky point - is what the decision reads.

    .venv/bin/python labs/deep_rollout_eval.py --rows <fold> ... --temperature 0.7 --out rs-1.jsonl
    python labs/best_of_n.py --runs /tmp/eval-search/rs-*.jsonl --set <fold>
"""

from __future__ import annotations

import argparse
import glob
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from deep_rollout_eval import summarise
from reward_delta import load, rescore, set_rows

INFORMATIVE = (
    "answered",
    "refused",
    "over_decline",
    "refusal_right",
    "citation_rate",
    "number_recall",
    "mean_reward",
)


def sample_paths(patterns: list[str], out: str | None = None) -> list[pathlib.Path]:
    """The files to read, without the one this run is about to write.

    A glob like `v2-rs-*.jsonl` happily picks up the previous best-of-N file, which then counts as
    one more sample: harmless when the pick is idempotent, silently wrong otherwise.
    """
    written = pathlib.Path(out).resolve() if out else None
    found = {
        resolved
        for pattern in patterns
        for entry in glob.glob(pattern)
        if (resolved := pathlib.Path(entry).resolve()) != written
    }
    return sorted(found)


def pick(samples: list[dict], source: dict) -> dict | None:
    """The best sample for one row, with its reward re-read from the tree's `score()`."""
    scored: list[tuple[float, dict]] = []
    for row in samples:
        pair = rescore(row, source)
        if pair is None:
            continue
        total, _ = pair
        row = dict(row)
        row["reward"] = total
        scored.append((total, row))
    if not scored:
        return None
    return max(scored, key=lambda item: item[0])[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", nargs="+", required=True, help="samples, one file per run")
    parser.add_argument("--set", required=True, help="the set they were cut from")
    parser.add_argument("--out", default=None, help="where to write the best-of-N rows")
    args = parser.parse_args(argv)

    paths = sample_paths(args.runs, args.out)
    sources = set_rows(pathlib.Path(args.set))
    sample_rows: list[dict[str, dict]] = [{row["id"]: row for row in load(path)} for path in paths]
    ids = [row_id for row_id in sample_rows[0] if str(row_id) in sources]
    print(f"семплов: {len(paths)}, строк: {len(ids)}")
    for path in paths:
        print(f"  {path}")

    best: list[dict] = []
    for n in range(1, len(sample_rows) + 1):
        chosen = {}
        for row_id in ids:
            rows = [rows[row_id] for rows in sample_rows[:n] if row_id in rows]
            row = pick(rows, sources[str(row_id)])
            if row is not None:
                chosen[row_id] = row
        best = list(chosen.values())
        summary = summarise(best, mode="answer")
        head = "  ".join(f"{field}={summary.get(field)}" for field in INFORMATIVE)
        print(f"N={n}  {head}")

    if args.out and best:
        with pathlib.Path(args.out).open("w", encoding="utf-8") as handle:
            for row in best:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"лучший из {len(sample_rows)}: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
