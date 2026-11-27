"""One dataset out of many runs, judged by one rule, with the split it already has.

Rows arrive from three places: the repacked first pass (`plain-v1-w12k.jsonl`), the test-bucket
run, and the top-up. Each was built by a slightly different version of the builder, so the
merge is where the single quality gate is applied - `sft_build.fact_in`, once, to every row,
old and new. `meta.usable` is the builder's own verdict and is kept, but a row that cannot be
re-verified is not trained on just because it was paid for in March.

Nothing is deleted: rows that fail are written to `<out>-rejected.jsonl` with the reason.

    uv run python labs/sft_merge.py \
        --base ~/.cache/ocrrag/sft/dataset/plain-v1-w12k.jsonl \
        --run ~/.cache/ocrrag/sft/runs/20261103T140326Z-sft \
        --out ~/.cache/ocrrag/sft/dataset/plain-v2.jsonl
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sft_build

REFUSALS = {"refusal"}


def load_base(path: pathlib.Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_run(path: pathlib.Path) -> list[dict[str, Any]]:
    return load_base(path / "records.jsonl")


def reason(row: dict[str, Any]) -> str | None:
    """Why this row must not be trained on, or None. One function, so the rule is visible."""
    meta = row["meta"]
    variant = meta.get("variant", "")
    target = row.get("target") or {}
    if meta.get("usable") is False:
        return f"unusable:{variant}"
    if variant in {"rejected-question", "ambiguous", "duplicate", "window-miss"}:
        return f"variant:{variant}"
    if variant in REFUSALS:
        if target.get("refused") is not True:
            return "refusal-that-answered"
        # The builder refuses to *make* a refusal on a visible fact, but the gate never asked, and
        # rows written before that machinery existed carry no `substituted`/`judge_answerable` to
        # reveal it. Measured on `plain-v2`: 268 of 469 train refusals quote their own `reference`
        # verbatim inside the window - i.e. 57% of the refusal signal taught the model to deny a
        # fact lying in front of it. The check is a string comparison, so it costs nothing.
        window = "\n".join(str(m.get("content") or "") for m in (row.get("messages") or [])[1:])
        if window.strip() and sft_build.contains(window, row.get("reference") or ""):
            return "refusal-on-visible-fact"
        return None
    if target.get("refused") is True:
        return "positive-refused"
    if not (target.get("text") or "").strip():
        return "empty-target"
    if not sft_build.fact_in(target["text"], row.get("reference") or ""):
        return "fact-not-in-answer"
    # The served prompt requires an id in square brackets on every fact, and the schema check in
    # `sft_lint` rejects an uncited positive outright. Three of them arrived from a builder run that
    # finished answering before it cited; training on them teaches the model that an uncited answer
    # is acceptable, which is the one habit the citation column exists to prevent.
    if "[" not in str(target["text"]):
        return "positive-without-citation"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sft_merge", description=__doc__.splitlines()[0])
    parser.add_argument("--base", type=pathlib.Path, action="append", default=[])
    parser.add_argument("--run", type=pathlib.Path, action="append", default=[])
    parser.add_argument("--out", required=True, type=pathlib.Path)
    parser.add_argument(
        "--answerer-label",
        default="",
        help="rewrite meta.answerer on every row: one build has one teacher, and rows written "
        "by an older builder label the same teacher differently",
    )
    args = parser.parse_args(argv)

    sources: list[tuple[str, list[dict[str, Any]]]] = []
    for path in args.base:
        sources.append((path.expanduser().name, load_base(path.expanduser())))
    for path in args.run:
        sources.append((path.expanduser().name, load_run(path.expanduser())))

    seen: dict[str, dict[str, Any]] = {}
    rejected: list[dict[str, Any]] = []
    counted: collections.Counter[str] = collections.Counter()
    kept = 0
    for name, rows in sources:
        for row in rows:
            meta = row["meta"]
            key = f"{meta['chunk_id']}:{meta['variant']}"
            if key in seen:
                counted["duplicate-chunk"] += 1
                continue
            why = reason(row)
            if why:
                rejected.append({**row, "rejected": why, "source": name})
                counted[why] += 1
                continue
            # Rows written before `sft_runs.Run.record` derived an id, and rows from the
            # repack, all end up in one file: the merge is where the shape is made uniform.
            row.setdefault("id", key)
            if args.answerer_label:
                # The shim was started as `--model gemini-3.8-flash-high --effort medium`, which
                # `agy` resolves to `gemini-3.8-flash-medium`. Every row this build paid for was
                # answered by Medium; leaving the old label would claim a teacher that never ran.
                row["meta"]["answerer"] = args.answerer_label
            seen[key] = row
            kept += 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as sink:
        for row in seen.values():
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
    reject_path = args.out.with_name(args.out.stem + "-rejected.jsonl")
    with reject_path.open("w", encoding="utf-8") as sink:
        for row in rejected:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")

    by_split: collections.Counter[str] = collections.Counter()
    by_variant: collections.Counter[str] = collections.Counter()
    by_category: collections.Counter[str] = collections.Counter()
    for row in seen.values():
        by_split[row["meta"]["split"]] += 1
        by_variant[row["meta"]["variant"]] += 1
        by_category[row["meta"].get("category") or "unlabelled"] += 1
    refusals = sum(1 for row in seen.values() if row["meta"]["variant"] in REFUSALS)
    print(f"kept {kept} rows, rejected {len(rejected)} -> {reject_path}")
    print(f"  why: {dict(sorted(counted.items()))}")
    print(f"  split: {dict(sorted(by_split.items()))}")
    print(f"  variant: {dict(sorted(by_variant.items()))}")
    print(f"  category: {dict(sorted(by_category.items()))}")
    print(f"  refusals: {refusals}/{kept} = {refusals / max(kept, 1):.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
