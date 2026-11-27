"""Does the refusal threshold survive live retrieval, or only the windows the dataset was built on?

Every judge measurement so far read the fragments out of the dataset row. Those fragments were
chosen by the builder at the moment the answer was paid for: same corpus, same reranker, but a
different planner and a different day. Production retrieves now, so the honest question is whether
the number that separates "the fragments hold the answer" from "they do not" still separates it when
the window comes from a live search.

The window is not rebuilt here by hand: it is built by `sft_build.Builder.shown_text`, which is the
same helper the dataset and serving use, so the fragments this probe scores are the fragments the
answerer would be given. `--dataset` supplies the questions and the labels only.

    uv run python labs/sufficiency_live.py --rows <merged>.jsonl --split test \
        --rerank http://127.0.0.1:8090 --out ~/.cache/ocrrag/sft/live-test-cache.jsonl

Rows whose gold variant is neither `positive` nor `refusal` are skipped: an `ambiguous` question has
no defensible label, and counting it either way is how the refusal labels got poisoned in the first
place. The cache is append-only, so re-running after an interruption costs only the rows still
missing.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sft_build
import sft_rig
from ocrrag_core import load_spec
from ocrrag_core.pipeline import Pipeline


def auc(pairs: list[tuple[float, int]]) -> float:
    positive = [score for score, gold in pairs if gold == 1]
    negative = [score for score, gold in pairs if gold == 0]
    if not positive or not negative:
        return float("nan")
    wins = 0.0
    for high in positive:
        for low in negative:
            wins += 1.0 if high > low else 0.5 if high == low else 0.0
    return wins / (len(positive) * len(negative))


MIN_REF_CHARS = 12


def live_label(window: str, reference: str) -> int | None:
    """1 when the live window cannot support the answer, 0 when it can, None when unknowable.

    The dataset's refusal label describes a window the builder had *engineered*: it retrieved, then
    dropped every fragment that stated the reference, and only then asked the teacher. Production
    drops nothing. On the same corpus and the same retriever, the fact comes back - measured on 11
    refusal rows, 9 had their reference inside the live window, and the five opened by hand were
    genuine (a key rate of 12,0% for August 2023 is in the document; no retrieval needed).

    So a refusal row is not a live refusal. The only claim that is checkable without a model is
    whether the reference's own numbers and words are in the window, and `sft_build.fact_in` is
    that check. Short references cannot be checked: `2019` is in every window of a 2023 report, and
    a 4-character match says nothing.
    """
    ref = (reference or "").strip()
    if len(ref) < MIN_REF_CHARS:
        return None
    return 0 if sft_build.fact_in(window, ref) else 1


def load_labels(rows_path: pathlib.Path, split: str) -> list[dict[str, object]]:
    rows = []
    for line in rows_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        meta = row.get("meta") or {}
        if meta.get("split") != split:
            continue
        variant = meta.get("variant")
        if variant not in ("positive", "refusal"):
            continue
        ident = meta.get("id") or row.get("id") or meta.get("chunk_id")
        rows.append(
            {
                "key": f"{ident}:{variant}",
                "question": str(row.get("question") or ""),
                "reference": str(row.get("reference") or ""),
                "gold": int(variant == "refusal"),
            }
        )
    return rows


async def main() -> int:
    parser = argparse.ArgumentParser(prog="sufficiency_live", description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=pathlib.Path, required=True)
    parser.add_argument("--split", default="test")
    parser.add_argument("--rerank", default="http://127.0.0.1:8090")
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    labels = load_labels(args.rows.expanduser(), args.split)
    if args.limit:
        labels = labels[: args.limit]
    out = args.out.expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    cached = (
        {
            json.loads(line)["key"]: json.loads(line)
            for line in out.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        if out.exists()
        else {}
    )
    todo = [row for row in labels if row["key"] not in cached]
    print(f"строк {len(labels)}, в кэше {len(cached)}, к работе {len(todo)}")

    spec = load_spec(sft_rig.render_spec())
    reasons: collections.Counter[str] = collections.Counter()
    async with await Pipeline.build(spec, sft_rig.registry()) as pipeline:
        builder = sft_build.Builder(spec, pipeline)
        with out.open("a", encoding="utf-8") as sink:
            for index, row in enumerate(todo, 1):
                question = str(row["question"])
                if not question:
                    reasons["no question"] += 1
                    continue
                hits = await pipeline.retrieve(question, k=spec.options.retrieve.k)
                # The window is the served prompt, not a text this probe assembles: `messages()`
                # is the same helper the dataset and serving use, and it reports which chunks
                # survived the budget. Those chunks were already scored by the reranker on the way
                # in - the same server, the same text - so asking it again is not a second
                # measurement, only a second wait: two minutes per row, four hours for the split.
                messages, shown = builder.messages(question, hits)
                survived = set(shown)
                kept = [hit.score for hit in hits if hit.chunk.id in survived]
                if not kept:
                    reasons["empty window"] += 1
                    continue
                window = messages[1]["content"]
                record = {
                    "key": row["key"],
                    "gold": row["gold"],
                    "max": -max(kept),
                    "fragments": len(kept),
                    "chars": len(window),
                    # The label production can defend: the fact is absent from this window.
                    "live": live_label(window, str(row.get("reference") or "")),
                    "ref_chars": len(str(row.get("reference") or "").strip()),
                }
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                sink.flush()
                cached[row["key"]] = record
                if index % 20 == 0:
                    print(f"  {index}/{len(todo)}", flush=True)

    collected = [(cached[row["key"]]["max"], row["gold"]) for row in labels if row["key"] in cached]
    refusals = sum(gold for _, gold in collected)
    share = refusals / max(len(collected), 1)
    print(f"собрано {len(collected)} групп, отказов {refusals} ({share:.0%})")
    if reasons:
        print("пропуски:", dict(reasons))
    print(f"AUC перевёрнутого максимума на живом окне: {auc(collected):.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
