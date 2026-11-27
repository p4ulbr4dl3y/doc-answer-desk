"""Does BM25 fix the lexical half? Same chunks, same analyzer, one formula swapped.

The pgvector lexical branch ranks with `ts_rank_cd`: cover density, no IDF, no term-frequency
saturation. The OR-semantics report showed the consequence - a long question pulls up
paragraphs that repeat generic words ("год", "лицо", "случай") and the lexical list alone
scores nDCG@10 0.571 against 0.783 for dense.

This lab computes BM25 over the tsvectors already stored in the same table: the analyzer is
the same `russian` config, so the only variable is the ranking formula. It does not touch
the plugin, the schema or the ingest path - if the formula pays off, it moves into
`search_lexical` and gets a paired rerun there.

Frequencies come from `ts_stat` on the stored `tsv`, so there is no second tokenizer to drift
from the index. `k1=1.2`, `b=0.75`, IDF is the always-positive Lucene form.

Usage:
    uv run python labs/lexical_bm25.py --split dev \
        --json /tmp/opencode/bm25-dev.json --scores-dir /tmp/opencode/bm25-dev
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
from pathlib import Path

import anyio
import psycopg
from ocrrag_core import Hit, Pipeline
from ocrrag_core.fusion import reciprocal_rank_fusion
from ocrrag_eval import (
    CachingRegistry,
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

K1 = 1.2
B = 0.75
DSN = os.environ.get("OCRRAG_PG_DSN", "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag")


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


def _fusion(dense: list, lexical: list, *, k: int, weight: float = 1.0) -> list:
    weights = None if weight == 1.0 else [1.0, weight]
    return reciprocal_rank_fusion([dense, lexical], k=k, weights=weights)[: len(dense)]


def _doc_lengths(conn: psycopg.Connection, table: str, ns: str) -> dict[str, int]:
    rows = conn.execute(
        f"""
        SELECT c.chunk_id, COALESCE(sum(s.nentry), 0) AS doc_len
        FROM {table} AS c,
             ts_stat(format('SELECT tsv FROM {table} WHERE ns = %%L AND chunk_id = %%L',
                            c.ns, c.chunk_id)) AS s
        WHERE c.ns = %s
        GROUP BY c.chunk_id
        """,
        (ns,),
    ).fetchall()
    return {chunk_id: int(doc_len) for chunk_id, doc_len in rows}


def _query_terms(conn: psycopg.Connection, query: str) -> list[str]:
    row = conn.execute("SELECT tsvector_to_array(to_tsvector('russian', %s))", (query,)).fetchone()
    return list(row[0]) if row else []


def _term_frequencies(
    conn: psycopg.Connection, table: str, ns: str, terms: list[str]
) -> dict[str, dict[str, int]]:
    """chunk_id -> {term: tf} for the query terms only; one pass over the namespace."""
    if not terms:
        return {}
    rows = conn.execute(
        f"""
        SELECT c.chunk_id, s.word, s.nentry
        FROM {table} AS c,
             ts_stat(format('SELECT tsv FROM {table} WHERE ns = %%L AND chunk_id = %%L',
                            c.ns, c.chunk_id)) AS s
        WHERE c.ns = %s AND s.word = ANY(%s)
        """,
        (ns, terms),
    ).fetchall()
    result: dict[str, dict[str, int]] = {}
    for chunk_id, word, nentry in rows:
        result.setdefault(chunk_id, {})[word] = int(nentry)
    return result


def _bm25_hits(
    hits_by_id: dict[str, Hit],
    freqs: dict[str, dict[str, int]],
    doc_lengths: dict[str, int],
    terms: list[str],
    total: int,
    avgdl: float,
    k: int,
    k1: float = K1,
    b: float = B,
) -> list[Hit]:
    """Score every chunk that matched at least one term; ties break by chunk_id."""
    df = {term: sum(1 for tf in freqs.values() if term in tf) for term in terms}
    idf = {term: math.log(1 + (total - df[term] + 0.5) / (df[term] + 0.5)) for term in terms}
    scored: list[tuple[float, str]] = []
    for chunk_id, tf in freqs.items():
        dl = doc_lengths.get(chunk_id, 0) or 1
        norm = k1 * (1 - b + b * dl / avgdl) if avgdl else k1
        score = 0.0
        for term in terms:
            count = tf.get(term, 0)
            if count:
                score += idf[term] * count * (k1 + 1) / (count + norm)
        scored.append((score, chunk_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    result = []
    for score, chunk_id in scored[:k]:
        hit = hits_by_id[chunk_id]
        result.append(hit.model_copy(update={"score": score, "score_kind": "bm25"}))
    return result


async def run(args: argparse.Namespace) -> int:
    registry = build_registry(smoke=False)
    if args.embed_cache:
        registry = CachingRegistry(registry, args.embed_cache)
    spec = load_spec_with_overrides(args.spec, tokenizer=args.tokenizer)
    pipeline = await Pipeline.build(spec, registry)
    try:
        documents, chunks = await ingest_corpus(pipeline, load_corpus(args.corpus))
        resolved = resolve_evidence(load_dataset(args.dataset), chunks, documents)
        dataset = select_split(resolved, args.split)
        embedder = pipeline.part("embedder")
        store = pipeline.part("store")
        reranker = pipeline.part("reranker") if args.rerank else None
        rrf_k = spec.options.retrieve.rrf_k
        ns = pipeline.namespace
        store_stage = spec.stage("store")
        table = store_stage.config.get("table", "chunks") if store_stage else "chunks"

        # Autocommit: this connection is open for the whole run, and an idle read transaction
        # blocks `ALTER TABLE` in a concurrent ingest/eval for minutes.
        with psycopg.connect(DSN, autocommit=True) as conn:
            doc_lengths = _doc_lengths(conn, table, ns)
            total = len(doc_lengths)
            avgdl = statistics.fmean(doc_lengths.values()) if doc_lengths else 0.0
            by_id = {chunk.id: Hit(chunk=chunk, score=0.0, score_kind="cosine") for chunk in chunks}

            names = [
                "dense",
                "ts_rank_cd",
                "lexical",
                "bm25",
                "fused",
                "fused_bm25",
                "fused_bm25_w0.5",
            ]
            rerank_variants = args.rerank_variant or ["dense", "bm25", "fused_bm25"]
            if args.rerank:
                names += [f"{variant}+rerank" for variant in rerank_variants]
            predictions: dict[str, list[Prediction]] = {name: [] for name in names}
            rows = []
            total_questions = len(dataset.questions)
            for index, question in enumerate(dataset.questions, start=1):
                vector = (await embedder.embed([question.query], spec.options.embed, kind="query"))[
                    0
                ]
                dense = await store.query(ns, vector, args.k, None)
                lexical = await store.search_lexical(ns, question.query, args.k, None)
                terms = _query_terms(conn, question.query)
                freqs = _term_frequencies(conn, table, ns, terms)
                bm25 = _bm25_hits(
                    by_id, freqs, doc_lengths, terms, total, avgdl, args.k, args.k1, args.b
                )

                rankings = {
                    "dense": dense,
                    "ts_rank_cd": _ts_rank_cd_hits(conn, table, ns, question.query, args.k, by_id),
                    "lexical": lexical,
                    "bm25": bm25,
                    "fused": _fusion(dense, lexical, k=rrf_k),
                    "fused_bm25": _fusion(dense, bm25, k=rrf_k),
                    "fused_bm25_w0.5": _fusion(dense, bm25, k=rrf_k, weight=0.5),
                }
                if reranker is not None:
                    opts = spec.options.rerank.model_copy(update={"top_n": args.k})
                    print(f"  [{index}/{total_questions}] {question.id}", flush=True)
                    for variant in rerank_variants:
                        name = f"{variant}+rerank"
                        if not question.relevant_chunk_ids:
                            # Refusal rows carry no relevant chunk: every retrieval metric
                            # ignores them, so do not spend reranker calls. Keep the row for
                            # alignment.
                            rankings[name] = rankings[variant]
                            continue
                        rankings[name] = await reranker.rerank(
                            question.query, rankings[variant], opts
                        )
                ids = {name: [hit.chunk.id for hit in hits] for name, hits in rankings.items()}
                for name, hits in rankings.items():
                    predictions[name].append(_prediction(question.id, hits))
                relevant = set(question.relevant_chunk_ids)

                def rank_of(name: str, ids=ids, relevant=relevant) -> int | None:
                    return next(
                        (i + 1 for i, chunk_id in enumerate(ids[name]) if chunk_id in relevant),
                        None,
                    )

                rows.append(
                    {
                        "id": question.id,
                        "terms": terms,
                        "dense_rank": rank_of("dense"),
                        "lexical_rank": rank_of("lexical"),
                        "bm25_rank": rank_of("bm25"),
                        "new_candidates_lexical": len(set(ids["lexical"]) - set(ids["dense"])),
                        "new_candidates_bm25": len(set(ids["bm25"]) - set(ids["dense"])),
                        "relevant_only_in_lexical": bool(relevant & set(ids["lexical"]))
                        and not bool(relevant & set(ids["dense"])),
                        "relevant_only_in_bm25": bool(relevant & set(ids["bm25"]))
                        and not bool(relevant & set(ids["dense"])),
                    }
                )

        summary = {
            "experiment": "lexical-bm25",
            "dataset": dataset.name,
            "namespace": ns,
            "questions": len(dataset.questions),
            "answerable": sum(1 for q in dataset.questions if q.relevant_chunk_ids),
            "k": args.k,
            "rrf_k": rrf_k,
            "bm25": {"k1": K1, "b": B, "idf": "ln(1 + (N - df + 0.5) / (df + 0.5))"},
            "corpus": {"chunks": total, "avgdl": round(avgdl, 3)},
            "variants": {},
            "candidates": {
                "bm25_hits_mean": statistics.fmean(
                    len(prediction.chunk_ids) for prediction in predictions["bm25"]
                ),
                "new_candidates_lexical_mean": statistics.fmean(
                    row["new_candidates_lexical"] for row in rows
                ),
                "new_candidates_bm25_mean": statistics.fmean(
                    row["new_candidates_bm25"] for row in rows
                ),
                "relevant_only_in_lexical": sum(row["relevant_only_in_lexical"] for row in rows),
                "relevant_only_in_bm25": sum(row["relevant_only_in_bm25"] for row in rows),
            },
            "per_question": rows,
        }

        print(
            f"{summary['dataset']}: {summary['answerable']} answerable, k={args.k}, rrf_k={rrf_k}"
        )
        print(f"chunks {total}, avgdl {avgdl:.1f}, k1={args.k1}, b={args.b}")
        print("| ranking | recall@10 | mrr@10 | nDCG@10 | recall@40 | doc_recall@10 |")
        print("| --- | ---: | ---: | ---: | ---: | ---: |")
        for name, items in predictions.items():
            scores = evaluate(items, dataset.questions)
            summary["variants"][name] = scores
            print(
                f"| {name} | {scores['recall@10']:.4f} | {scores['mrr@10']:.4f} "
                f"| {scores['ndcg@10']:.4f} | {scores['recall@40']:.4f} "
                f"| {scores['doc_recall@10']:.4f} |"
            )

        old = summary["variants"]["ts_rank_cd"]
        new = summary["variants"]["bm25"]
        print(
            f"\nts_rank_cd -> bm25: nDCG@10 {old['ndcg@10']:.4f} -> {new['ndcg@10']:.4f} "
            f"({(new['ndcg@10'] - old['ndcg@10']) * 100:+.1f} п.п.), "
            f"mrr {old['mrr@10']:.4f} -> {new['mrr@10']:.4f}"
        )
        candidates = summary["candidates"]
        print(
            f"new candidates outside dense top-{args.k}: "
            f"ts_rank_cd {candidates['new_candidates_lexical_mean']:.2f}, "
            f"bm25 {candidates['new_candidates_bm25_mean']:.2f}"
        )
        print(
            f"relevant only in lexical: ts_rank_cd {candidates['relevant_only_in_lexical']}, "
            f"bm25 {candidates['relevant_only_in_bm25']}"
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
                safe = name.replace("+", "-")
                write_question_scores(
                    directory / f"scores-{safe}.jsonl",
                    per_question_scores(items, dataset.questions),
                )
            print(f"written: {directory}/scores-*.jsonl")
    finally:
        await pipeline.aclose()
    return 0


def _ts_rank_cd_hits(
    conn: psycopg.Connection,
    table: str,
    ns: str,
    query: str,
    k: int,
    hits_by_id: dict[str, Hit],
) -> list[Hit]:
    """The previous first stage, kept as the baseline for a paired delta on the same ingest.

    Cover density over the same `tsv`, same OR query: only the scoring formula differs from
    BM25, so the pair isolates the formula on questions the old report never measured.
    """
    sql = f"""
        WITH q AS MATERIALIZED (
            SELECT (
                SELECT string_agg(quote_literal(lexeme), ' | ')
                FROM unnest(tsvector_to_array(to_tsvector('russian', %s))) AS lexeme
            )::tsquery AS query
        )
        SELECT c.chunk_id
        FROM {table} AS c, q
        WHERE c.ns = %s AND c.tsv @@ q.query
        ORDER BY ts_rank_cd(c.tsv, q.query) DESC, c.chunk_id
        LIMIT %s
    """
    rows = conn.execute(sql, (query, ns, k)).fetchall()
    return [
        hits_by_id[chunk_id].model_copy(update={"score_kind": "lexical"})
        for (chunk_id,) in rows
        if chunk_id in hits_by_id
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", default="configs/experiments/replay-giga-dense-rerank.yaml")
    parser.add_argument("--corpus", default=str(Path.home() / "work/corpus/distill-ocr/subset30"))
    parser.add_argument("--dataset", default="data/golden/distill-subset30-v0.jsonl")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--k", type=int, default=40)
    parser.add_argument("--tokenizer", default=str(Path.home() / "models/gguf/tokenizer-giga.json"))
    parser.add_argument("--embed-cache", default="/tmp/opencode/embed-cache.sqlite")
    parser.add_argument("--json", default="")
    parser.add_argument("--scores-dir", default="")
    parser.add_argument(
        "--k1", type=float, default=K1, help="BM25 term-frequency saturation (lab only)"
    )
    parser.add_argument("--b", type=float, default=B, help="BM25 length normalisation (lab only)")
    parser.add_argument(
        "--rerank",
        action="store_true",
        help="also score reranked variants (needs the reranker stage)",
    )
    parser.add_argument(
        "--rerank-variant",
        action="append",
        default=[],
        choices=["dense", "bm25", "fused_bm25"],
        help="which pre-rerank ranking to rerank; repeatable, default all three",
    )
    return anyio.run(run, parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
