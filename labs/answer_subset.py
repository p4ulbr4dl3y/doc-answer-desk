"""Fix the answer-eval slice of v1: 40 answerable and 20 refusal questions from dev.

Answer metrics cost money per question and are slow, so the dev answer baseline runs on a
subset. The subset must be *fixed and committed*: a slice picked at run time makes two
reports incomparable, and a slice picked after seeing the scores is a result, not a baseline.

The rule is positional and depends on nothing but the dataset: from `split=dev`, an even
stride over the answerable ids and over the refusal ids, both in id order. v1's ids are
grouped by type, so "the first 40" would be all `fact` rows; a stride keeps the type and
document mix of the side it samples.

    uv run python labs/answer_subset.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

DEFAULT_SOURCE = Path("data/golden/distill-subset30-v1.jsonl")
DEFAULT_OUT = Path("data/golden/distill-subset30-v1-dev60.jsonl")
ANSWERABLE = 40
REFUSALS = 20


def _stride(rows: list[dict], size: int) -> list[dict]:
    """Even stride: `size` rows spread over the whole list, deterministic and type-agnostic."""
    if size >= len(rows):
        return rows
    step = len(rows) / size
    return [rows[int(index * step)] for index in range(size)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--split", default="dev")
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in args.source.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    side = [row for row in rows if row.get("split") == args.split]
    answerable = _stride(
        sorted((row for row in side if not row.get("must_refuse")), key=lambda row: row["id"]),
        ANSWERABLE,
    )
    refusals = _stride(
        sorted((row for row in side if row.get("must_refuse")), key=lambda row: row["id"]),
        REFUSALS,
    )
    chosen = sorted(answerable + refusals, key=lambda row: row["id"])
    if len(answerable) != ANSWERABLE or len(refusals) != REFUSALS:
        raise SystemExit(
            f"{args.source}: {len(answerable)} answerable and {len(refusals)} refusals "
            f"on split={args.split!r}, wanted {ANSWERABLE} and {REFUSALS}"
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in chosen) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "out": str(args.out),
                "questions": len(chosen),
                "answerable": len(answerable),
                "refusals": len(refusals),
                "documents": len(
                    {item["document_id"] for row in chosen for item in row.get("evidence") or []}
                ),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
