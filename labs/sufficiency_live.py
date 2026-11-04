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
from prompt_parts import split_hits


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


def rerank(url: str, question: str, fragments: list[str]) -> float:
    import httpx

    reply = httpx.post(
        f"{url.rstrip('/')}/v1/rerank",
        json={"query": question, "documents": fragments, "top_n": len(fragments)},
        timeout=600.0,
    )
    reply.raise_for_status()
    # Higher relevance means "this fragment answers the question", so the refusal signal is the
    # negation of the best score - the same single sign flip every other judge measurement uses.
    return -max(float(item["relevance_score"]) for item in reply.json()["results"])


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
                # is the same helper the dataset and serving use, and `split_hits` reads fragments
                # back out of the user turn. Handing it the assembled text instead of the message
                # list was the first version, and it died on the first row.
                messages, _shown = builder.messages(question, hits)
                asked, fragments = split_hits(messages)
                window = messages[1]["content"]
                if not fragments:
                    reasons["empty window"] += 1
                    continue
                score = rerank(args.rerank, asked or question, fragments)
                record = {
                    "key": row["key"],
                    "gold": row["gold"],
                    "max": score,
                    "fragments": len(fragments),
                    "chars": len(window),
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
