"""What would a change to the reward have paid on the stand we already ran?

The reward is the experiment, and a stand costs a T4 minute per row. A run row keeps the answer,
its citations and what the searches bought (`window_text` - *observations*, empty in an answer-mode
run), and `--set` supplies the prompt and the reference, so a new or re-signed term can be priced
against the last stand before any GPU touches it. When the change is one term added to `score()`
the difference is exact:

    old = new - terms["answered_without_fact"]

The world is rebuilt the way the live loop builds it - the first two prompt messages plus the
observations - because that is what `fact_visible` is computed from.

    python labs/reward_delta.py --run /tmp/eval-search/v2-hybrid-t4b.jsonl \\
        --set /tmp/eval-search/v2-hybrid-41-fixed2.jsonl
"""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from deep_fact import cited_fragment_holds_fact, fact_in
from deep_reward import Turn, score


def load(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def set_rows(path: pathlib.Path) -> dict[str, dict]:
    """`meta.id -> the set row`, for its reference and the prompt it handed over."""
    return {str(row["meta"]["id"]): row for row in load(path) if row.get("meta", {}).get("id")}


def rescore(row: dict, source: dict) -> tuple[float, float] | None:
    """`(new, old)` totals, or `None` when the row cannot be judged offline."""
    meta = source.get("meta") or {}
    reference = str(meta.get("reference") or "")
    prompt = "\n".join(
        str(message.get("content") or "") for message in (source.get("prompt") or [])[:2]
    )
    if not reference or not prompt:
        return None
    world = prompt + "\n" + str(row.get("window_text") or "")
    result = score(
        Turn(
            kind="refusal" if row.get("refused") else "final",
            text=str(row.get("answer") or ""),
            seen_ids=frozenset(row.get("window_ids") or []),
        ),
        reference=reference,
        category=str(meta.get("category") or ""),
        fact_visible=fact_in(world, reference),
        # Older runs carry the row's own `answerable` only sometimes; the set's flags decide.
        answerable=bool(row.get("answerable", meta.get("fact_elsewhere"))),
        cited_fact=cited_fragment_holds_fact(world, str(row.get("answer") or ""), reference),
    )
    # Every term a defect added, so `old` is the reward the stand actually paid: 18 (a confident
    # answer with no fact in the window) and 19 (a citation of the neighbouring cell).
    added = sum(result.terms.get(term, 0.0) for term in ("answered_without_fact", "missed_slice"))
    return result.total, result.total - added


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="jsonl of a stand")
    parser.add_argument("--set", required=True, help="the set it was cut from")
    parser.add_argument("--examples", type=int, default=8)
    args = parser.parse_args(argv)

    sources = set_rows(pathlib.Path(args.set))
    before: list[float] = []
    after: list[float] = []
    moved: list[tuple[str, float, float, str]] = []
    skipped = 0
    for row in load(pathlib.Path(args.run)):
        if row.get("reward") is None or row.get("mode", "answer") != "answer":
            continue
        source = sources.get(str(row.get("id")))
        pair = rescore(row, source) if source else None
        if pair is None:
            skipped += 1
            continue
        new, old = pair
        before.append(old)
        after.append(new)
        if abs(new - old) > 1e-9:
            moved.append((str(row.get("id")), old, new, str(row.get("answer") or "")[:80]))

    mean = lambda values: round(statistics.mean(values), 3) if values else None  # noqa: E731
    print(f"строк с наградой: {len(before)}" + (f", пропущено {skipped}" if skipped else ""))
    print(f"mean_reward: было {mean(before)} стало {mean(after)}")
    print(f"строк, где награда сдвинулась: {len(moved)}")
    for row_id, old, new, text in moved[: args.examples]:
        print(f"  {row_id}: {old} -> {new} | {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
