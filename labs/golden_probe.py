"""Measure how far a rewritten question pushes its gold chunk in the dense ranking.

This is the counterfactual behind the `hard` label: the same evidence, the same answer, only
the wording changes. If a paraphrase reliably drops the gold chunk below the cut-off, then a
hard slice can be *drafted* rather than waited for; if it does not, the set's difficulty is a
property of the corpus and the retriever, not of the phrasing, and no amount of rewriting
will produce the slice.

Usage:
    uv run python labs/golden_probe.py \
        --base /tmp/opencode/golden-v1/accepted.jsonl \
        --paraphrases /tmp/opencode/golden-v1/paraphrase-out.json \
        --out /tmp/opencode/golden-v1/probe.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import anyio
from ocrrag_core import Pipeline
from ocrrag_eval import (
    CachingRegistry,
    build_registry,
    ingest_corpus,
    load_corpus,
    load_dataset,
    resolve_evidence,
)
from ocrrag_eval.runner import load_spec_with_overrides

DENSE_K = 100


def bucket(rank: int | None) -> str:
    if rank is None:
        return "none"
    for edge in (5, 10, 40):
        if rank <= edge:
            return f"<={edge}"
    return "41+"


async def main(args: argparse.Namespace) -> int:
    base = {
        row["id"]: row
        for row in (
            json.loads(line)
            for line in Path(args.base).read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    paraphrases = json.loads(Path(args.paraphrases).read_text(encoding="utf-8"))

    rewritten = []
    for item in paraphrases:
        row = dict(base[item["id"]])
        row["query"] = item["query"]
        row["id"] = f"probe-{row['id']}"
        rewritten.append(row)

    rows_path = Path(args.out).with_suffix(".jsonl")
    rows_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rewritten) + "\n", encoding="utf-8"
    )

    registry = build_registry(smoke=False)
    if args.embed_cache:
        registry = CachingRegistry(registry, args.embed_cache)
    spec = load_spec_with_overrides(args.spec, tokenizer=args.tokenizer)
    pipeline = await Pipeline.build(spec, registry)
    try:
        documents, chunks = await ingest_corpus(pipeline, load_corpus(args.corpus))
        dataset = resolve_evidence(load_dataset(rows_path), chunks, documents)
        store = pipeline.part("store")
        embedder = pipeline.part("embedder")
        namespace = pipeline.namespace
        print(f"namespace {namespace}, chunks {len(chunks)}")

        results = []
        for question in dataset.questions:
            gold = set(question.relevant_chunk_ids)
            vector = (await embedder.embed([question.query], spec.options.embed, kind="query"))[0]
            dense = await store.query(namespace, vector, DENSE_K, None)
            rank = next(
                (index for index, hit in enumerate(dense, start=1) if hit.chunk.id in gold), None
            )
            results.append(
                {
                    "id": question.id.removeprefix("probe-"),
                    "query": question.query,
                    "query_original": base[question.id.removeprefix("probe-")]["query"],
                    "gold": len(gold),
                    "dense_rank": rank,
                    "bucket": bucket(rank),
                }
            )

        moved = [row for row in results if row["dense_rank"] is None or row["dense_rank"] > 40]
        payload = {
            "why": "does paraphrasing move a gold chunk out of dense top-40?",
            "rows": len(results),
            "became_hard": len(moved),
            "buckets": {
                name: sum(1 for row in results if row["bucket"] == name)
                for name in ("<=5", "<=10", "<=40", "41+", "none")
            },
            "per_row": results,
        }
        Path(args.out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print(json.dumps({k: payload[k] for k in ("rows", "became_hard", "buckets")}, indent=1))
        for row in results:
            print(f"  {row['id']:12} rank {row['dense_rank']!s:>5}  {row['query'][:70]}")
    finally:
        await pipeline.aclose()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", default="configs/experiments/replay-giga-dense-rerank.yaml")
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--base", default="/tmp/opencode/golden-v1/accepted.jsonl")
    parser.add_argument("--paraphrases", default="/tmp/opencode/golden-v1/paraphrase-out.json")
    parser.add_argument("--tokenizer", default=str(Path.home() / "models/gguf/tokenizer-giga.json"))
    parser.add_argument("--embed-cache", default="/tmp/opencode/embed-cache-golden-v1.sqlite")
    parser.add_argument("--out", default="/tmp/opencode/golden-v1/probe.json")
    raise SystemExit(anyio.run(main, parser.parse_args()))
