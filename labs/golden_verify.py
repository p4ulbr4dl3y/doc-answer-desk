"""Check the finalized v1 file the way the evaluator will read it.

`golden_finalize.py` builds the file from the draft plus the rank pass; this script starts from
the file itself and resolves every quote through the same `resolve_evidence` the evaluator uses.
It is the difference between "the row looked right in my draft" and "this quote labels a chunk
of this ingest" - a quote that resolves into nothing or into nine chunks is a defect the metrics
would silently absorb.

Usage:
    uv run python labs/golden_verify.py
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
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

MAX_GOLD = 4


async def main(args: argparse.Namespace) -> int:
    registry = build_registry(smoke=False)
    if args.embed_cache:
        registry = CachingRegistry(registry, args.embed_cache)
    spec = load_spec_with_overrides(args.spec, tokenizer=args.tokenizer)
    pipeline = await Pipeline.build(spec, registry)
    try:
        documents, chunks = await ingest_corpus(pipeline, load_corpus(args.corpus))
        dataset = resolve_evidence(load_dataset(args.dataset), chunks, documents)
        print(
            f"chunks {len(chunks)}, documents {len(documents)}, questions {len(dataset.questions)}"
        )

        problems: list[str] = []
        gold_sizes = Counter()
        answerable = 0
        documents_seen: set[str] = set()
        pages: dict[str, set[tuple[str, int | None]]] = {"dev": set(), "heldout": set()}
        two_quote = 0
        for question in dataset.questions:
            for item in question.evidence:
                pages[question.split].add((item.document_id, item.page))
            if question.must_refuse:
                if question.relevant_chunk_ids:
                    problems.append(f"{question.id}: a refusal resolved into gold chunks")
                continue
            answerable += 1
            gold = question.relevant_chunk_ids
            gold_sizes[len(gold)] += 1
            two_quote += len(question.evidence) > 1
            documents_seen.update(item.document_id for item in question.evidence)
            if not gold:
                problems.append(f"{question.id}: no chunk carries the quote")
            elif len(gold) > MAX_GOLD:
                problems.append(f"{question.id}: quote resolves into {len(gold)} chunks")
            if not question.evidence:
                problems.append(f"{question.id}: answerable row without evidence")

        crossing = pages["dev"] & pages["heldout"]
        if crossing:
            problems.append(f"{len(crossing)} (document, page) pairs cross the split")
        if len(documents_seen) != len(documents):
            missing = {Path(item.source).stem for item in documents} - documents_seen
            problems.append(f"documents without a row: {sorted(missing)}")

        summary = {
            "questions": len(dataset.questions),
            "answerable": answerable,
            "refusals": len(dataset.questions) - answerable,
            "documents_covered": len(documents_seen),
            "gold_chunks": dict(sorted(gold_sizes.items())),
            "two_quote_share": round(two_quote / max(1, answerable), 4),
            "split_pages": {side: len(items) for side, items in pages.items()},
            "problems": problems,
        }
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        return 1 if problems else 0
    finally:
        await pipeline.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", default="configs/experiments/replay-giga-dense-rerank.yaml")
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--dataset", default="data/golden/distill-subset30-v1.jsonl")
    parser.add_argument("--tokenizer", default=str(Path.home() / "models/gguf/tokenizer-giga.json"))
    parser.add_argument("--embed-cache", default="/tmp/opencode/embed-cache-golden-v1.sqlite")
    raise SystemExit(anyio.run(main, parser.parse_args()))
