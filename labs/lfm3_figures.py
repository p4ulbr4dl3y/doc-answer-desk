#!/usr/bin/env python3
"""Figures an answer states that the model was never shown.

The report's own `invented` line asks whether a figure is in the gold answer or the question, and
that question is the wrong one twice over:

- a table window carries hundreds of numbers, and an answer that reads the neighbouring cell is
  grounded in what the model saw while being "invented" by that rule;
- the gold answer is one rendering of one cell, so anything else the window contains counts against
  the model even when it is right.

The only fabrication this can prove is a number that appears in neither the window nor the question.
So the reference is the served user message, byte for byte - the same text the model was given.

Grouping is `id:variant` and the map is checked for collisions. That is not defensive habit: the
dataset shares one `id` between a positive row and its refusal, and a bare-`id` key silently
overwrote half the windows once already.

    uv run python labs/lfm3_figures.py --rows .../test.jsonl eval/v3-*.jsonl eval/v6-*.jsonl ...
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from facts import figures_outside


def load(path: pathlib.Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def windows(rows: list[dict]) -> dict[str, str]:
    """Key -> the served user message, with a collision treated as an error."""
    seen: dict[str, str] = {}
    for row in rows:
        meta = row["meta"]
        key = f"{meta['id']}:{meta['variant']}"
        if key in seen:
            raise SystemExit(f"две строки с ключом {key}: карта окон перезапишется, это уже было")
        seen[key] = row["prompt"][-1]["content"]
    return seen


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--rows", required=True, type=pathlib.Path, help="the test.jsonl that was served"
    )
    parser.add_argument(
        "files", nargs="+", type=pathlib.Path, help="eval jsonl, one per model/quant"
    )
    parser.add_argument("--label", action="append", default=[])
    parser.add_argument("--examples", type=int, default=2)
    args = parser.parse_args()

    served = windows(load(args.rows))
    for index, path in enumerate(args.files):
        label = args.label[index] if index < len(args.label) else path.stem
        rows = load(path)
        answered = [r for r in rows if not r.get("refused")]
        bad: list[tuple[str, list[str]]] = []
        for row in answered:
            key = row["key"]
            window = served.get(key)
            if window is None:
                raise SystemExit(f"{label}: строка {key} не найдена в {args.rows}")
            extra = figures_outside(row.get("answer") or "", window)
            if extra:
                bad.append((key, sorted(extra)))
        figures = sum(len(extra) for _, extra in bad)
        share = 100.0 * len(bad) / len(answered) if answered else 0.0
        print(
            f"{label}: {len(bad)} из {len(answered)} отвеченных строк "
            f"({share:.1f}%), цифр {figures}"
        )
        for key, extra in bad[: args.examples]:
            print(f"    {key}: {', '.join(extra)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
