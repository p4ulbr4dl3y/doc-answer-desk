"""Build a row-level table index and measure row recall on the dev slice.

Research code: it may read the database, print progress and write JSONL snapshots.
The production path must not import this module.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import re
import sqlite3
import struct
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import psycopg

from ocrrag_lib_answer.tables import TABLE_RE, _TableParser

# FROZEN COPY: `lib-answer/terms.py` was removed as dead code (only this probe used it).
# The 5-letter stem and this stop list are what the numbers in this directory were measured
# with, so they stay here verbatim instead of following the module out.
_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")
_QUERY_STOP = frozenset(
    {
        "каков",
        "какова",
        "каково",
        "каковы",
        "какой",
        "какая",
        "какое",
        "какие",
        "каком",
        "какому",
        "каким",
        "сколько",
        "величина",
        "величины",
        "объем",
        "объема",
        "размер",
        "размера",
        "показатель",
        "показателя",
        "значение",
        "значения",
        "составил",
        "составила",
        "составило",
        "составит",
        "было",
        "был",
        "была",
        "были",
        "будет",
        "нужно",
        "нужен",
        "нужна",
        "требуется",
        "указан",
        "указана",
        "указано",
        "указать",
        "пожалуйста",
        "год",
        "года",
        "году",
        "годов",
        "годы",
        "месяц",
        "месяца",
        "месяцев",
        "дата",
        "даты",
        "число",
        "количество",
        "всего",
        "итого",
        "за",
        "на",
        "по",
        "в",
        "во",
        "с",
        "до",
        "из",
        "от",
        "для",
        "и",
        "или",
        "а",
        "но",
        "что",
        "это",
        "при",
        "после",
        "перед",
        "более",
        "менее",
        "около",
        "также",
        "про",
        "чем",
        "как",
        "где",
        "когда",
        "который",
        "которая",
        "которое",
        "которые",
        "указанный",
        "указанная",
    }
)


def query_terms(text: str) -> list[str]:
    """Content words of a question, folded to a five-letter prefix."""
    return [
        token.casefold().replace("ё", "е")[:5]
        for token in _WORD_RE.findall(text)
        if len(token) >= 3 and token.casefold().replace("ё", "е") not in _QUERY_STOP
    ]


ROOT = Path(__file__).resolve().parent
DSN = "postgresql://yegor@127.0.0.1:5432/ocrrag"
NS = "ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_2b02488c"
WS = re.compile(r"\s+")
TAG = re.compile(r"<[^>]+>")
TABLE_OPEN_RE = re.compile(r"<table\b[^>]*>.*?(?:</table>|$)", re.DOTALL | re.IGNORECASE)
EMBED_URL = "http://127.0.0.1:8085/v1/embeddings"
EMBED_CACHE = ROOT / "../../../data/cache/retrieval-v2/row-index.sqlite"
EMBED_CACHE = EMBED_CACHE.resolve()
EMBED_BATCH = 64
QUERY_PREFIX = "Instruct: Найди фрагмент документа, отвечающий на вопрос пользователя\nQuery: "
DATASET = ROOT / "sets/dev-table-refusal.jsonl"
RERANK_URL = "http://127.0.0.1:8085/v1/rerank"
RERANK_CACHE = ROOT / "../../../data/cache/retrieval-v2/row-rerank.sqlite"
RERANK_CACHE = RERANK_CACHE.resolve()
RERANK_BATCH = 16


def norm(text: str) -> str:
    value = html.unescape(TAG.sub(" ", text)).casefold().replace("ё", "е")
    return WS.sub(" ", value).strip()


def rows_from_table(table_html: str) -> list[dict[str, Any]]:
    parser = _TableParser()
    parser.feed(table_html)
    parser.close_all()
    rows = parser.rows
    if not rows:
        return []
    thead = [row for row in rows if row.in_thead]
    if thead:
        header = thead
        body = [row for row in rows if not row.in_thead]
    else:
        header = [row for row in rows if row.cells and all(cell.is_th for cell in row.cells)]
        body = [row for row in rows if row not in header]
    head_text = " ".join(cell.text for row in header for cell in row.cells if cell.text.strip())
    out: list[dict[str, Any]] = []
    for index, row in enumerate(body):
        cells = [cell.text.strip() for cell in row.cells]
        if not any(cells):
            continue
        out.append(
            {
                "row_index": index,
                "header": head_text,
                "cells": cells,
                "text": " | ".join([head_text, *cells]) if head_text else " | ".join(cells),
            }
        )
    return out


def extract(chunks: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for chunk_id, document_id, text in chunks:
        for table_index, match in enumerate(TABLE_OPEN_RE.finditer(text)):
            try:
                rows = rows_from_table(match.group(0))
            except Exception:
                continue
            for row in rows:
                row["row_id"] = f"{chunk_id}:{table_index}:{row['row_index']}"
                row["chunk_id"] = chunk_id
                row["document_id"] = document_id
                row["table_index"] = table_index
                records.append(row)
    return records


def build(limit: int) -> None:
    with psycopg.connect(DSN, autocommit=True) as conn:
        chunks = conn.execute(
            "select chunk_id, document_id, text from rv2_chunks where ns=%s"
            " and text ilike '%%<table%%' order by chunk_id",
            (NS,),
        ).fetchall()
    records = extract(chunks)[:limit] if limit else extract(chunks)
    out = ROOT / "runs/row-index.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"chunks={len(chunks)} rows={len(records)} out={out}")


def _decode(vector: bytes) -> list[float]:
    return list(struct.unpack(f"{len(vector) // 4}f", vector))


def _encode(vector: list[float]) -> bytes:
    return struct.pack(f"{len(vector)}f", *vector)


def _embed(texts: list[str]) -> list[list[float]]:
    response = httpx.post(EMBED_URL, json={"input": texts}, timeout=300)
    response.raise_for_status()
    return [item["embedding"] for item in response.json()["data"]]


def embed() -> None:
    EMBED_CACHE.parent.mkdir(parents=True, exist_ok=True)
    records = [json.loads(line) for line in (ROOT / "runs/row-index.jsonl").open()]
    with sqlite3.connect(EMBED_CACHE) as cache:
        cache.execute(
            "create table if not exists row_embeddings"
            " (row_id text primary key, dim integer not null, vector blob not null)"
        )
        have = {row[0] for row in cache.execute("select row_id from row_embeddings")}
        pending = [record for record in records if record["row_id"] not in have]
        print(f"rows={len(records)} cached={len(have)} pending={len(pending)}", flush=True)
        started = time.time()
        for offset in range(0, len(pending), EMBED_BATCH):
            batch = pending[offset : offset + EMBED_BATCH]
            vectors = _embed([record["text"][:8000] for record in batch])
            cache.executemany(
                "insert or replace into row_embeddings(row_id, dim, vector) values (?,?,?)",
                [
                    (record["row_id"], len(vector), _encode(vector))
                    for record, vector in zip(batch, vectors, strict=False)
                ],
            )
            cache.commit()
            if offset % (EMBED_BATCH * 20) == 0:
                elapsed = time.time() - started
                print(
                    f"{offset + len(batch)}/{len(pending)} {elapsed:.0f}s",
                    flush=True,
                )
        print(f"embedded={len(pending)} total={len(records)}", flush=True)


def _quote_cells(quote: str) -> list[str]:
    parser = _TableParser()
    parser.feed(f"<table>{quote}</table>")
    parser.close_all()
    if not parser.rows:
        return []
    return [cell.text.strip() for cell in parser.rows[0].cells if cell.text.strip()]


def _gold_ids(question: dict[str, Any], rows: list[dict[str, Any]]) -> set[str]:
    relevant = set(question.get("relevant_chunk_ids") or ())
    quotes = [str(item.get("quote") or "") for item in question.get("evidence") or ()]
    wanted = [_quote_cells(quote) for quote in quotes if quote]
    gold: set[str] = set()
    for row in rows:
        cell_norms = {norm(cell) for cell in row["cells"]}
        if any(cells and all(norm(cell) in cell_norms for cell in cells) for cells in wanted):
            gold.add(row["row_id"])
    if gold:
        return gold
    reference = norm(str(question.get("reference_answer") or ""))
    if reference:
        for row in rows:
            if row["chunk_id"] in relevant and reference in norm(row["text"]):
                gold.add(row["row_id"])
    return gold


def evaluate(top: int) -> None:
    records = [json.loads(line) for line in (ROOT / "runs/row-index.jsonl").open()]
    with sqlite3.connect(EMBED_CACHE) as cache:
        vectors = {
            row[0]: _decode(row[1])
            for row in cache.execute("select row_id, vector from row_embeddings")
        }
    records = [record for record in records if record["row_id"] in vectors]
    matrix = np.asarray([vectors[record["row_id"]] for record in records], dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-12
    questions = [
        question
        for question in map(json.loads, DATASET.open())
        if question.get("type") == "table" and not question.get("must_refuse")
    ]
    hits = {1: 0, 5: 0, 20: 0, top: 0}
    details: list[dict[str, Any]] = []
    for question in questions:
        query = QUERY_PREFIX + question["query"]
        vector = np.asarray(_embed([query])[0], dtype=np.float32)
        vector /= np.linalg.norm(vector) + 1e-12
        scores = matrix @ vector
        order = np.argsort(-scores)[:top]
        gold = _gold_ids(question, records)
        ranked = [records[int(index)]["row_id"] for index in order]
        found = next((rank for rank, row_id in enumerate(ranked, 1) if row_id in gold), None)
        for k in hits:
            if found is not None and found <= k:
                hits[k] += 1
        details.append(
            {
                "id": question["id"],
                "gold_rows": len(gold),
                "found_rank": found,
                "top_row": ranked[0] if ranked else None,
                "top_chunk": records[int(order[0])]["chunk_id"] if len(order) else None,
            }
        )
        print(f"{question['id']} gold={len(gold)} rank={found}", flush=True)
    total = len(questions)
    result = {
        "questions": total,
        "rows": len(records),
        "recall": {str(k): round(v / total, 4) for k, v in hits.items()},
        "misses": [item for item in details if item["found_rank"] is None],
    }
    out = ROOT / "runs/row-recall.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    rows_out = ROOT / "runs/row-recall.rows.jsonl"
    with rows_out.open("w") as handle:
        for item in details:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(json.dumps(result["recall"], ensure_ascii=False), "misses", len(result["misses"]))


def _tokens(text: str) -> list[str]:
    return [
        word[:5].casefold().replace("ё", "е")
        for word in re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", text)
        if len(word) >= 3
    ]


def _bm25(
    records: list[dict[str, Any]],
    matrix: np.ndarray,
    questions: list[dict[str, Any]],
    top: int,
) -> None:
    tokenized = [_tokens(record["text"]) for record in records]
    lengths = [len(tokens) for tokens in tokenized]
    average = sum(lengths) / max(len(lengths), 1)
    postings: dict[str, list[tuple[int, int]]] = {}
    for index, tokens in enumerate(tokenized):
        for term, count in Counter(tokens).items():
            postings.setdefault(term, []).append((index, count))
    total = len(records)
    idf = {
        term: math.log(1 + (total - len(items) + 0.5) / (len(items) + 0.5))
        for term, items in postings.items()
    }
    hits = {"lexical": {1: 0, 5: 0, 20: 0, top: 0}, "rrf": {1: 0, 5: 0, 20: 0, top: 0}}
    details: dict[str, list[dict[str, Any]]] = {"lexical": [], "rrf": []}
    for question in questions:
        terms = query_terms(question["query"])
        lexical = [0.0] * total
        for term in set(terms):
            for index, count in postings.get(term, ()):
                norm = 1 - 0.75 + 0.75 * lengths[index] / max(average, 1)
                lexical[index] += idf.get(term, 0.0) * count * 2.2 / (count + 1.2 * norm)
        gold = _gold_ids(question, records)
        lexical_order = sorted(range(total), key=lambda index: lexical[index], reverse=True)[:top]
        vector = np.asarray(_embed([QUERY_PREFIX + question["query"]])[0], dtype=np.float32)
        vector /= np.linalg.norm(vector) + 1e-12
        embedding_order = list(np.argsort(-(matrix @ vector))[:top])
        fused = [0.0] * total
        for rank, index in enumerate(embedding_order, 1):
            fused[int(index)] += 1 / (60 + rank)
        for rank, index in enumerate(lexical_order, 1):
            fused[int(index)] += 1 / (60 + rank)
        rrf_order = sorted(range(total), key=lambda index: fused[index], reverse=True)[:top]
        for name, order in (("lexical", lexical_order), ("rrf", rrf_order)):
            ranked = [records[int(index)]["row_id"] for index in order]
            found = next((rank for rank, row_id in enumerate(ranked, 1) if row_id in gold), None)
            for k in hits[name]:
                if found is not None and found <= k:
                    hits[name][k] += 1
            details[name].append(
                {"id": question["id"], "gold_rows": len(gold), "found_rank": found}
            )
        print(
            f"{question['id']} lexical={details['lexical'][-1]['found_rank']} rrf={details['rrf'][-1]['found_rank']}",
            flush=True,
        )
    result = {
        "questions": len(questions),
        "rows": total,
        "recall": {
            name: {str(k): round(value / len(questions), 4) for k, value in counts.items()}
            for name, counts in hits.items()
        },
        "misses": {
            name: [item for item in items if item["found_rank"] is None]
            for name, items in details.items()
        },
    }
    (ROOT / "runs/row-lexical.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(result["recall"], ensure_ascii=False))


def _load_matrix() -> tuple[list[dict[str, Any]], np.ndarray]:
    records = [json.loads(line) for line in (ROOT / "runs/row-index.jsonl").open()]
    with sqlite3.connect(EMBED_CACHE) as cache:
        vectors = {
            row[0]: _decode(row[1])
            for row in cache.execute("select row_id, vector from row_embeddings")
        }
    records = [record for record in records if record["row_id"] in vectors]
    matrix = np.asarray([vectors[record["row_id"]] for record in records], dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-12
    return records, matrix


def _rerank_batch(query: str, texts: list[str], cache: sqlite3.Connection) -> list[float]:
    keys = [hashlib.sha256((query + "\0" + text).encode()).hexdigest() for text in texts]
    found = {
        key: score
        for key, score in cache.execute(
            f"select key, score from row_scores where key in ({','.join('?' * len(keys))})",
            keys,
        )
    }
    missing = [index for index, key in enumerate(keys) if key not in found]
    if missing:
        body = {"query": query, "documents": [texts[index] for index in missing]}
        response = httpx.post(RERANK_URL, json=body, timeout=600)
        response.raise_for_status()
        for item in response.json()["results"]:
            score = item.get("score", item.get("relevance_score"))
            if score is None:
                raise RuntimeError(f"rerank result has no score: {item}")
            found[keys[missing[int(item["index"])]]] = float(score)
        cache.executemany(
            "insert or replace into row_scores(key, score) values (?,?)",
            [(key, found[key]) for key in keys if key in found],
        )
        cache.commit()
    return [found[key] for key in keys]


def evaluate_rerank(top: int, keep: int) -> None:
    records, matrix = _load_matrix()
    questions = [
        question
        for question in map(json.loads, DATASET.open())
        if question.get("type") == "table" and not question.get("must_refuse")
    ]
    RERANK_CACHE.parent.mkdir(parents=True, exist_ok=True)
    hits = {1: 0, 5: 0, 20: 0, keep: 0}
    details: list[dict[str, Any]] = []
    with sqlite3.connect(RERANK_CACHE) as cache:
        cache.execute(
            "create table if not exists row_scores (key text primary key, score real not null)"
        )
        for question in questions:
            vector = np.asarray(_embed([QUERY_PREFIX + question["query"]])[0], dtype=np.float32)
            vector /= np.linalg.norm(vector) + 1e-12
            order = np.argsort(-(matrix @ vector))[:top]
            candidates = [records[int(index)] for index in order]
            scores: list[float] = []
            for offset in range(0, len(candidates), RERANK_BATCH):
                batch = candidates[offset : offset + RERANK_BATCH]
                scores.extend(
                    _rerank_batch(
                        question["query"],
                        [record["text"][:8000] for record in batch],
                        cache,
                    )
                )
            ranked = [
                record
                for _, record in sorted(
                    zip(scores, candidates, strict=False),
                    key=lambda item: item[0],
                    reverse=True,
                )
            ]
            gold = _gold_ids(question, records)
            found = next(
                (rank for rank, row in enumerate(ranked, 1) if row["row_id"] in gold),
                None,
            )
            for k in hits:
                if found is not None and found <= k:
                    hits[k] += 1
            details.append(
                {
                    "id": question["id"],
                    "gold_rows": len(gold),
                    "found_rank": found,
                    "top_row": ranked[0]["row_id"] if ranked else None,
                }
            )
            print(f"{question['id']} gold={len(gold)} rank={found}", flush=True)
    total = len(questions)
    result = {
        "questions": total,
        "rows": len(records),
        "candidates": top,
        "recall": {str(k): round(v / total, 4) for k, v in hits.items()},
        "misses": [item for item in details if item["found_rank"] is None],
    }
    (ROOT / "runs/row-rerank.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    )
    with (ROOT / "runs/row-rerank.rows.jsonl").open("w") as handle:
        for item in details:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(json.dumps(result["recall"], ensure_ascii=False), "misses", len(result["misses"]))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--embed", action="store_true")
    parser.add_argument("--eval", action="store_true")
    parser.add_argument("--rerank", action="store_true")
    parser.add_argument("--lexical", action="store_true")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--keep", type=int, default=20)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if args.build:
        build(args.limit)
    elif args.embed:
        embed()
    elif args.eval:
        evaluate(args.top)
    elif args.rerank:
        evaluate_rerank(args.top, args.keep)
    elif args.lexical:
        records, matrix = _load_matrix()
        questions = [
            question
            for question in map(json.loads, DATASET.open())
            if question.get("type") == "table" and not question.get("must_refuse")
        ]
        _bm25(records, matrix, questions, args.top)
    else:
        parser.error("choose --build, --embed, --eval, --rerank or --lexical")


if __name__ == "__main__":
    main()
