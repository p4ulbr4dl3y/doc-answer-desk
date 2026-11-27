"""Pick the refusal threshold by what each kind of mistake costs, not by balanced accuracy.

`labs/sufficiency_stack.py` chooses its threshold by balanced accuracy, which silently states that a
missed invention and a needless decline cost the same. They do not. A needless decline sends a
question the model could already answer through escalation: one extra search, one extra generation,
a slower answer. A missed invention puts a number in front of the reader that no fragment contains,
and the whole point of this pipeline is that the reader can check it. So the two errors are priced
separately, and the threshold is the one that minimises the bill.

The measurement is threshold-free per row (the reranker's score over its fragments, aggregated), and
the cost is computed per group, so a row is counted once however many fragments it has.

    uv run python labs/sufficiency_threshold.py CACHE.jsonl --feature max --miss 10

`CACHE.jsonl` is what `labs/sufficiency_probe.py` writes: one line per group with `gold` (1 = the
fragments do not answer) and the aggregates. Nothing is refitted here, so a threshold chosen this
way is honest only on rows the score never saw - pass the cache of a held-out split.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys


def auc(pairs: list[tuple[float, int]]) -> float:
    """Rank-based AUC, so the number does not depend on the scale llama.cpp returns."""
    pos = [score for score, gold in pairs if gold == 1]
    neg = [score for score, gold in pairs if gold == 0]
    if not pos or not neg:
        return float("nan")
    wins = 0.0
    for high in pos:
        for low in neg:
            wins += 1.0 if high > low else 0.5 if high == low else 0.0
    return wins / (len(pos) * len(neg))


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="sufficiency_threshold", description=__doc__.splitlines()[0]
    )
    parser.add_argument("cache", type=pathlib.Path)
    parser.add_argument("--feature", default="max")
    parser.add_argument(
        "--miss", type=float, default=10.0, help="cost of answering without an answer"
    )
    parser.add_argument(
        "--decline", type=float, default=1.0, help="cost of declining an answerable row"
    )
    parser.add_argument(
        "--equal-cost", action="store_true", help="the balanced-accuracy optimum, for comparison"
    )
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in args.cache.expanduser().read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # `max` is answer-high, so the refusal signal is its negation; the sign is applied once, here.
    pairs = [(-float(row["scores"][args.feature]), int(row["gold"])) for row in rows]
    refusals = sum(gold for _, gold in pairs)
    if not refusals or refusals == len(pairs):
        print(f"degenerate cache: {len(pairs)} groups, {refusals} refusals")
        return 1
    miss_cost = 1.0 if args.equal_cost else args.miss
    decline_cost = 1.0 if args.equal_cost else args.decline

    candidates = sorted({score for score, _ in pairs})
    best = None
    table = []
    for threshold in candidates:
        # Above the threshold the row is declined (sent to escalation); below it the answer stands.
        declined = [(score, gold) for score, gold in pairs if score >= threshold]
        escalated_refusals = sum(1 for _, gold in declined if gold == 1)
        # A *miss* is a row that needed escalation and did not get it - it stays a final answer with
        # no fragment behind it. Counting the escalated refusals as misses was the first version of
        # this file, and it read 0.4% escalation as a 1-miss optimum: the two sets are complements,
        # and only one of them costs an invented number.
        missed = refusals - escalated_refusals
        needless = sum(1 for _, gold in declined if gold == 0)  # answerable row sent away
        cost = missed * miss_cost + needless * decline_cost
        row = (cost / len(pairs), threshold, len(declined) / len(pairs), missed, needless)
        table.append(row)
        if best is None or row[0] < best[0]:
            best = row

    cost_per_row, threshold, share, missed, needless = best
    share_of_refusals = refusals / len(pairs)
    print(
        f"групп {len(pairs)}, отказов {refusals} ({share_of_refusals:.0%}), признак {args.feature}"
    )
    print(f"AUC {auc(pairs):.4f}")
    print(f"цены: пропущенное изобретение {miss_cost:g}, напрасный отказ {decline_cost:g}")
    print(
        f"порог {threshold:+.4f}: уходит на эскалацию {share:.1%} строк, "
        f"пропущено изобретений {missed}, напрасных отказов {needless}, "
        f"цена на строку {cost_per_row:.3f}"
    )
    print("\n  порог    эскалация  пропущено  напрасно  цена/строка")
    for cost, thr, share, missed, needless in table[:: max(1, len(table) // 12)]:
        print(f"  {thr:+8.4f}  {share:8.1%}  {missed:9d}  {needless:8d}  {cost:11.3f}")
    medial = statistics.median([score for score, _ in pairs])
    print(f"\nмедиана признака {medial:+.4f} (для контроля знака)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
