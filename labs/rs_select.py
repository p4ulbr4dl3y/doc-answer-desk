"""Keep the answer the reward liked best, and teach the model its own pick.

The sampler already did the expensive half - N answers per row at temperature 0.7 - and the reward
picked one of them (`labs/best_of_n.py`). RS writes that pick back as the training completion: no
new queries, no policy gradient, just the best of what the model already said. GRPO is the same
idea without writing it down (move toward the pick, one generation pass per step), which is why this
file runs first: it is the cheap half of the experiment and it answers the same question.

    python labs/rs_select.py --fold /tmp/eval-search/v2-hybrid-41-fixed2.jsonl \
        --runs /tmp/eval-search/v2-rs-1.jsonl /tmp/eval-search/v2-rs-2.jsonl \
        --out /tmp/eval-search/rs-v2/train.jsonl \
        --holdout /tmp/eval-search/rs-v2/holdout.jsonl --val-every 4

The fold carries the prompt and the reference, the runs carry what the model answered. Two kinds of
row are dropped rather than guessed: one with no sample at all (nothing to learn from) and one whose
best of N still earns less than `--min-reward` (the fact never appeared, so the ceiling sits in the
window and not in the policy). The second pile is the hard-negative data the seam document asks for,
so it is written out instead of thrown away.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from best_of_n import pick
from deep_reward import is_refusal
from reward_delta import set_rows


def load(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def build(
    fold_path: pathlib.Path,
    run_paths: list[pathlib.Path],
    val_every: int,
    min_reward: float | None = None,
) -> tuple[list[dict], list[dict], dict[str, list[dict]], list[dict]]:
    """`(train, holdout, dropped, picks)` - train rows carry the sampled completion."""
    sources = set_rows(fold_path)
    runs = [{row["id"]: row for row in load(path)} for path in run_paths]
    train: list[dict] = []
    picks: list[dict] = []
    dropped: dict[str, list[dict]] = {"holdout": [], "no_sample": [], "low_reward": []}
    for index, row_id in enumerate(sorted(sources)):
        source = sources[row_id]
        if val_every and index % val_every == 0:
            dropped["holdout"].append(source)
            continue
        picked = pick([run[row_id] for run in runs if row_id in run], source)
        if picked is None:
            dropped["no_sample"].append(source)
            continue
        if min_reward is not None and float(picked["reward"]) < min_reward:
            dropped["low_reward"].append({**source, "pick": picked})
            continue
        picks.append(picked)
        train.append(
            {**source, "completion": [{"role": "assistant", "content": str(picked["answer"])}]}
        )
    return train, dropped["holdout"], dropped, picks


def write(path: pathlib.Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fold", required=True, help="rows with prompt + reference (hybrid_rows)")
    parser.add_argument("--runs", nargs="+", required=True, help="answer-mode runs of that fold")
    parser.add_argument("--out", required=True, help="the RS training set to write")
    parser.add_argument("--holdout", default=None, help="fold rows for every val-every-th id")
    parser.add_argument("--val-every", type=int, default=4, help="0 keeps every row for training")
    parser.add_argument(
        "--min-reward", type=float, default=0.0, help="drop a pick the reward hates"
    )
    parser.add_argument("--rejects", default=None, help="where to write the low-reward rows")
    args = parser.parse_args(argv)

    train, holdout, dropped, picks = build(
        pathlib.Path(args.fold),
        [pathlib.Path(path) for path in args.runs],
        args.val_every,
        args.min_reward,
    )
    if not picks:
        print("пусто: ни одна строка не получила годного семпла", file=sys.stderr)
        return 2
    write(pathlib.Path(args.out), train)
    if args.holdout:
        write(pathlib.Path(args.holdout), holdout)
    if args.rejects and dropped["low_reward"]:
        write(pathlib.Path(args.rejects), dropped["low_reward"])

    refusals = sum(1 for picked in picks if is_refusal(str(picked.get("answer") or "")))
    rewards = [float(picked.get("reward") or 0.0) for picked in picks]
    answered = len(picks) - refusals
    print(f"обучение: {len(train)} строк ({answered} ответов, {refusals} отказов)")
    print(f"холдаут: {len(holdout)} строк → {args.holdout}")
    for pile in ("no_sample", "low_reward"):
        if dropped[pile]:
            print(f"выпало ({pile}): {len(dropped[pile])}")
    if args.rejects and dropped["low_reward"]:
        print(f"низкая награда: {len(dropped['low_reward'])} строк → {args.rejects}")
    print(
        f"награда выбранного: средняя {sum(rewards) / len(rewards):.3f}, минимум {min(rewards):.3f}"
    )
    print(f"записано: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
