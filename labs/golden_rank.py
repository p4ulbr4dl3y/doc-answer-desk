"""Label drafted rows with the rank their own chunk gets from dense and from lexical.

The rank is measured after ingest with the current default spec, so the labels describe this
chopper, not a theoretical one. `hard` means gold is outside dense top-40: exactly the slice
where a lexical first stage can change the outcome, and the only slice that can make the
`hybrid + rerank` barrier measurable at all.

Usage:
    uv run python labs/golden_rank.py \
        --rows /tmp/opencode/golden-v1/accepted.jsonl \
        --out /tmp/opencode/golden-v1/ranks.json
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path

import anyio
from ocrrag_core import Pipeline, RawDoc
from ocrrag_eval import (
    CachingRegistry,
    build_registry,
    load_corpus,
    load_dataset,
    resolve_evidence,
)
from ocrrag_eval.runner import load_spec_with_overrides

DENSE_K = 100
LEXICAL_K = 40


def bucket(rank: int | None) -> str:
    if rank is None:
        return "none"
    if rank <= 5:
        return "1-5"
    if rank <= 10:
        return "6-10"
    if rank <= 40:
        return "11-40"
    return "41+"


async def main(args: argparse.Namespace) -> int:
    registry = build_registry(smoke=False)
    if args.embed_cache or args.rerank_cache:
        registry = CachingRegistry(registry, args.embed_cache or None, args.rerank_cache or None)
    spec = load_spec_with_overrides(args.spec, tokenizer=args.tokenizer)
    pipeline = await Pipeline.build(spec, registry)
    try:
        corpus = load_corpus(args.corpus)
        documents = []
        chunks = []
        for number, item in enumerate(corpus, start=1):
            raw = RawDoc(uri=item.uri, data=item.data, media_type=item.media_type)
            result = await pipeline.ingest_document(raw)
            documents.append(result.document)
            chunks.extend(result.chunks)
            print(
                f"ingest {number}/{len(corpus)} {item.doc_id} chunks={len(result.chunks)}",
                flush=True,
            )
        rows = resolve_evidence(load_dataset(args.rows), chunks, documents)
        store = pipeline.part("store")
        embedder = pipeline.part("embedder")
        namespace = pipeline.namespace
        print(f"namespace {namespace}, documents {len(documents)}, chunks {len(chunks)}")

        labelled = []
        total = len(rows.questions)
        for number, question in enumerate(rows.questions, start=1):
            gold = set(question.relevant_chunk_ids)
            record = {
                "id": question.id,
                "type": question.type,
                "must_refuse": question.must_refuse,
                "gold_chunks": sorted(gold),
            }
            if not gold:
                # A refusal has no gold chunk, so the useful signal is how close the best dense
                # hit is: if a refusal's top-1 looks like an answerable question's top-1, the
                # corpus probably does answer it and the row must be rewritten by hand.
                vector = (await embedder.embed([question.query], spec.options.embed, kind="query"))[
                    0
                ]
                dense = await store.query(namespace, vector, 1, None)
                record.update(
                    {
                        "dense_rank": None,
                        "lexical_rank": None,
                        "dense_top1_score": dense[0].score if dense else None,
                        "dense_top1_chunk": dense[0].chunk.id if dense else None,
                        "lexical_hits": len(
                            await store.search_lexical(namespace, question.query, LEXICAL_K, None)
                        ),
                    }
                )
                labelled.append(record)
                if number % 25 == 0 or number == total:
                    print(f"rank {number}/{total}", flush=True)
                continue
            vector = (await embedder.embed([question.query], spec.options.embed, kind="query"))[0]
            dense = await store.query(namespace, vector, DENSE_K, None)
            lexical = await store.search_lexical(namespace, question.query, LEXICAL_K, None)
            dense_rank = next(
                (index for index, hit in enumerate(dense, start=1) if hit.chunk.id in gold), None
            )
            lexical_rank = next(
                (index for index, hit in enumerate(lexical, start=1) if hit.chunk.id in gold), None
            )
            record.update(
                {
                    "dense_rank": dense_rank,
                    "lexical_rank": lexical_rank,
                    "dense_bucket": bucket(dense_rank),
                    "lexical_bucket": bucket(lexical_rank),
                    "hard": dense_rank is None or dense_rank > 40,
                    "lexical_only": bool(lexical_rank) and (dense_rank is None or dense_rank > 40),
                    "gold_count": len(gold),
                    "dense_top1_score": dense[0].score if dense else None,
                    "lexical_hits": len(lexical),
                }
            )
            labelled.append(record)
            if number % 25 == 0 or number == total:
                print(f"rank {number}/{total}", flush=True)

        answerable = [row for row in labelled if not row["must_refuse"]]
        refusals = [row for row in labelled if row["must_refuse"]]
        hard = [row for row in answerable if row.get("hard")]
        lexical_only = [row for row in answerable if row.get("lexical_only")]
        ranks = [row["dense_rank"] for row in answerable if row["dense_rank"]]
        answerable_top1 = sorted(
            row["dense_top1_score"] for row in answerable if row.get("dense_top1_score") is not None
        )
        cutoff = answerable_top1[len(answerable_top1) // 4] if answerable_top1 else None
        suspicious = [
            row["id"]
            for row in refusals
            if cutoff is not None
            and row.get("dense_top1_score") is not None
            and row["dense_top1_score"] >= cutoff
        ]
        summary = {
            "namespace": namespace,
            "documents": len(documents),
            "chunks": len(chunks),
            "rows": len(labelled),
            "answerable": len(answerable),
            "refusals": len(labelled) - len(answerable),
            "dense_buckets": dict(
                Counter(row.get("dense_bucket", "no-gold") for row in answerable)
            ),
            "lexical_buckets": dict(
                Counter(row.get("lexical_bucket", "no-gold") for row in answerable)
            ),
            "hard": len(hard),
            "hard_share": round(len(hard) / max(1, len(answerable)), 4),
            "lexical_only": len(lexical_only),
            "median_dense_rank": statistics.median(ranks) if ranks else None,
            "types_hard": dict(Counter(row["type"] for row in hard)),
            "no_gold_answerable": [row["id"] for row in answerable if not row.get("gold_chunks")],
            "refusal_top1": {
                "answerable_p25_score": cutoff,
                "median_answerable_score": statistics.median(answerable_top1)
                if answerable_top1
                else None,
                "median_refusal_score": statistics.median(
                    [
                        row["dense_top1_score"]
                        for row in refusals
                        if row.get("dense_top1_score") is not None
                    ]
                )
                if any(row.get("dense_top1_score") is not None for row in refusals)
                else None,
                "above_answerable_p25": suspicious,
            },
        }
        payload = {"summary": summary, "rows": labelled}
        Path(args.out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        print(f"written: {args.out}")
    finally:
        await pipeline.aclose()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", default="configs/experiments/replay-giga-dense-rerank.yaml")
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--rows", default="/tmp/opencode/golden-v1/accepted.jsonl")
    parser.add_argument("--tokenizer", default=str(Path.home() / "models/gguf/tokenizer-giga.json"))
    parser.add_argument("--embed-cache", default="/tmp/opencode/embed-cache-golden-v1.sqlite")
    parser.add_argument("--rerank-cache", default="/tmp/opencode/rerank-cache-golden-v1.sqlite")
    parser.add_argument("--out", default="/tmp/opencode/golden-v1/ranks.json")
    raise SystemExit(anyio.run(main, parser.parse_args()))
