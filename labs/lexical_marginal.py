"""What does the lexical half add on top of dense, and how should fusion weight it?

Answers four questions on one split of the golden set:

* how many chunks the lexical branch returns for a natural-language question;
* how many of them are **new** - outside dense top-k, i.e. the only way RRF can improve
  `recall@k` rather than reorder;
* whether a relevant chunk appears in the lexical list but not in the dense one;
* which fusion setting ranks better, per question, so a paired bootstrap can judge it.

The dense and fused rankings are built the way `Pipeline.retrieve` builds them for
`mode=hybrid` without a reranker (`store.query`, `store.search_lexical`,
`reciprocal_rank_fusion`). One ingest serves every variant: the same namespace holds the
vectors and the tsvectors, and the variants differ only in fusion arithmetic.

Usage:
    uv run python labs/lexical_marginal.py --split dev \
        --scores-dir /tmp/opencode/lexical-dev --json /tmp/opencode/lexical-dev.json
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

import anyio
from ocrrag_core import Pipeline
from ocrrag_core.fusion import reciprocal_rank_fusion
from ocrrag_eval import (
    Prediction,
    build_registry,
    evaluate,
    ingest_corpus,
    load_corpus,
    load_dataset,
    per_question_scores,
    resolve_evidence,
    select_split,
    write_question_scores,
)
from ocrrag_eval.runner import load_spec_with_overrides

METRICS = ("recall@10", "mrr@10", "ndcg@10", "recall@40", "doc_recall@10")


def _prediction(question_id: str, hits: list) -> Prediction:
    document_ids: list[str] = []
    for hit in hits:
        if hit.chunk.document_id not in document_ids:
            document_ids.append(hit.chunk.document_id)
    return Prediction(
        id=question_id,
        chunk_ids=tuple(hit.chunk.id for hit in hits),
        document_ids=tuple(document_ids),
    )


def _fusion(dense: list, lexical: list, *, k: int, weight: float | None = None) -> list:
    weights = None if weight is None else [1.0, weight]
    return reciprocal_rank_fusion([dense, lexical], k=k, weights=weights)[: len(dense)]


async def run(args: argparse.Namespace) -> int:
    registry = build_registry(smoke=False)
    spec = load_spec_with_overrides(args.spec, tokenizer=args.tokenizer)
    pipeline = await Pipeline.build(spec, registry)
    try:
        documents, chunks = await ingest_corpus(pipeline, load_corpus(args.corpus))
        resolved = resolve_evidence(load_dataset(args.dataset), chunks, documents)
        dataset = select_split(resolved, args.split)
        embedder = pipeline.part("embedder")
        store = pipeline.part("store")
        rrf_k = spec.options.retrieve.rrf_k

        predictions: dict[str, list[Prediction]] = {
            "dense": [],
            "lexical": [],
            "fused": [],
            "fused_w0.5": [],
            "fused_w0.25": [],
            "fused_lex10": [],
        }
        rows = []
        for question in dataset.questions:
            vector = (await embedder.embed([question.query], spec.options.embed, kind="query"))[0]
            dense = await store.query(pipeline.namespace, vector, args.k, None)
            lexical = await store.search_lexical(pipeline.namespace, question.query, args.k, None)
            rankings = {
                "dense": dense,
                "lexical": lexical,
                "fused": _fusion(dense, lexical, k=rrf_k),
                "fused_w0.5": _fusion(dense, lexical, k=rrf_k, weight=0.5),
                "fused_w0.25": _fusion(dense, lexical, k=rrf_k, weight=0.25),
                "fused_lex10": _fusion(dense, lexical[:10], k=rrf_k),
            }
            ids = {name: [hit.chunk.id for hit in hits] for name, hits in rankings.items()}
            for name, hits in rankings.items():
                predictions[name].append(_prediction(question.id, hits))
            relevant = set(question.relevant_chunk_ids)
            rows.append(
                {
                    "id": question.id,
                    "lexical_hits": len(lexical),
                    "new_candidates": len(set(ids["lexical"]) - set(ids["dense"])),
                    "relevant_in_dense": bool(relevant & set(ids["dense"])),
                    "relevant_in_lexical": bool(relevant & set(ids["lexical"])),
                    "dense_rank": next(
                        (i + 1 for i, cid in enumerate(ids["dense"]) if cid in relevant), None
                    ),
                    "lexical_rank": next(
                        (i + 1 for i, cid in enumerate(ids["lexical"]) if cid in relevant), None
                    ),
                }
            )

        summary = {
            "dataset": dataset.name,
            "namespace": pipeline.namespace,
            "questions": len(dataset.questions),
            "answerable": sum(1 for q in dataset.questions if q.relevant_chunk_ids),
            "k": args.k,
            "rrf_k": rrf_k,
            "variants": {},
            "candidates": {
                "lexical_hits_mean": statistics.fmean(row["lexical_hits"] for row in rows),
                "lexical_hits_median": statistics.median(row["lexical_hits"] for row in rows),
                "lexical_hits_zero": sum(1 for row in rows if row["lexical_hits"] == 0),
                "new_candidates_mean": statistics.fmean(row["new_candidates"] for row in rows),
                "new_candidates_max": max(row["new_candidates"] for row in rows),
                "relevant_only_in_lexical": sum(
                    1 for row in rows if not row["relevant_in_dense"] and row["relevant_in_lexical"]
                ),
                "relevant_only_in_dense": sum(
                    1 for row in rows if row["relevant_in_dense"] and not row["relevant_in_lexical"]
                ),
            },
            "per_question": rows,
        }

        print(
            f"{summary['dataset']}: {summary['answerable']} answerable, k={args.k}, rrf_k={rrf_k}"
        )
        print("| ranking | recall@10 | mrr@10 | nDCG@10 | recall@40 | doc_recall@10 |")
        print("| --- | ---: | ---: | ---: | ---: | ---: |")
        dense_scores = None
        for name, items in predictions.items():
            scores = evaluate(items, dataset.questions)
            summary["variants"][name] = scores
            print(
                f"| {name} | {scores['recall@10']:.4f} | {scores['mrr@10']:.4f} "
                f"| {scores['ndcg@10']:.4f} | {scores['recall@40']:.4f} "
                f"| {scores['doc_recall@10']:.4f} |"
            )
            if name == "dense":
                dense_scores = scores
            elif name != "lexical":
                diff = scores["ndcg@10"] - dense_scores["ndcg@10"]
                moved = sum(
                    1
                    for left, right in zip(items, predictions["dense"], strict=True)
                    if left.chunk_ids != right.chunk_ids
                )
                print(f"| _vs dense_ | | | {diff:+.4f} | | | reordered {moved} |")

        candidates = summary["candidates"]
        print(
            f"\nlexical hits: mean {candidates['lexical_hits_mean']:.2f}, "
            f"median {candidates['lexical_hits_median']}, "
            f"zero for {candidates['lexical_hits_zero']} questions"
        )
        print(
            f"new candidates outside dense top-{args.k}: "
            f"mean {candidates['new_candidates_mean']:.2f}, max {candidates['new_candidates_max']}"
        )
        print(
            f"relevant only in lexical: {candidates['relevant_only_in_lexical']}, "
            f"only in dense: {candidates['relevant_only_in_dense']}"
        )
        if args.json:
            Path(args.json).write_text(
                json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(f"\nwritten: {args.json}")
        if args.scores_dir:
            directory = Path(args.scores_dir)
            directory.mkdir(parents=True, exist_ok=True)
            for name, items in predictions.items():
                path = directory / f"scores-{name}.jsonl"
                write_question_scores(path, per_question_scores(items, dataset.questions))
            print(f"written: {directory}/scores-*.jsonl")
    finally:
        await pipeline.aclose()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", default="configs/experiments/replay-giga-hybrid.yaml")
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--dataset", default="data/golden/distill-subset30-v0.jsonl")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--k", type=int, default=40)
    parser.add_argument("--tokenizer", default=str(Path.home() / "models/gguf/tokenizer-giga.json"))
    parser.add_argument("--json", default="")
    parser.add_argument("--scores-dir", default="")
    return anyio.run(run, parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
