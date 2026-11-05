"""Join the recorded plain refusals with the plain SFT set and mark corpus truth.

The deep answerer only ever sees questions the primary refused. To say whether a deep
refusal is honest we need to know one thing about the corpus, not about the teacher:
does the fact the question asks about exist in the index at all?

The plain SFT set answers that. Every row knows the `chunk_id` the question was born
from and the `reference` (the fact). That chunk id is a content hash, so it is stable
across re-ingests: if it resolves in the target namespace, the fact is in the corpus and
a deep refusal is the harmful kind (the v6 lesson - refuse on an answerable question).
If it does not resolve, the fact is not in the corpus and a deep refusal is honest.

    .venv/bin/python labs/deep_rows.py \\
        --refusals ~/.cache/ocrrag/deep-trace/deep-refusals.jsonl \\
        --plain ~/.cache/ocrrag/deep-trace/plain-v2-merged-final.jsonl \\
        --namespace distill-ocr_uocr2-q4km-ru-20261028_giga_1024_2021b1ed \\
        --out ~/.cache/ocrrag/deep-trace/deep-rows.jsonl
"""

from __future__ import annotations

import argparse
import collections
import json
import re
from pathlib import Path
from typing import Any

import psycopg

DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


ID_IN_BRACKETS = re.compile(r"\[([0-9a-f]{16})\]")


def example_ids(rows: list[dict[str, Any]]) -> set[str]:
    """Ids the system prompt shows as a citation example, not as a real chunk.

    The plain system prompt says "cite like the header does: [3f9c1d2e7b6a4c50]".
    That id is not a chunk of the corpus, but the recording that produced the refusal
    rows scraped the ids out of the whole prompt, so it landed in `shown` of every row.
    """
    found: set[str] = set()
    for row in rows:
        for message in row.get("messages") or ():
            if message.get("role") == "system":
                found.update(ID_IN_BRACKETS.findall(str(message.get("content") or "")))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deep_rows", description=__doc__.splitlines()[0])
    parser.add_argument("--refusals", action="append", required=True)
    parser.add_argument("--plain", required=True, help="the plain SFT set (plain-v2-merged-final)")
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--dsn", default=DSN)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    plain = {row["id"]: row for row in read_jsonl(Path(args.plain).expanduser())}
    refusals: list[dict[str, Any]] = []
    for path in (Path(p).expanduser() for p in args.refusals):
        refusals.extend(read_jsonl(path))

    examples = example_ids(list(plain.values()))
    dropped = sum(1 for row in refusals for chunk in (row.get("shown") or ()) if chunk in examples)

    sources: dict[str, str] = {}
    for row in refusals:
        source = plain.get(row.get("id", ""))
        if source is None:
            continue
        meta = source.get("meta") or {}
        chunk = str(meta.get("chunk_id") or "")
        if chunk:
            sources[chunk] = str(source.get("reference") or "")

    present: set[str] = set()
    with psycopg.connect(args.dsn) as connection:
        cursor = connection.cursor()
        unique = list(sources)
        for start in range(0, len(unique), 500):
            cursor.execute(
                "select chunk_id from eval_chunks where ns = %s and chunk_id = any(%s)",
                (args.namespace, unique[start : start + 500]),
            )
            present.update(row[0] for row in cursor.fetchall())

    out_rows: list[dict[str, Any]] = []
    missing: list[str] = []
    for row in refusals:
        source = plain.get(row.get("id", ""))
        if source is None:
            missing.append(str(row.get("id")))
            continue
        meta = source.get("meta") or {}
        chunk = str(meta.get("chunk_id") or "")
        out_rows.append(
            {
                "id": row.get("id", ""),
                "query": str(row.get("query") or ""),
                "split": str(row.get("split") or meta.get("split") or "train"),
                "variant": str(row.get("variant") or "refusal"),
                "category": str(row.get("category") or meta.get("category") or ""),
                "document_id": str(row.get("document_id") or meta.get("document_id") or ""),
                "reference": str(source.get("reference") or ""),
                "source_chunk_id": chunk,
                "source_in_index": chunk in present,
                "fact_elsewhere": bool(row.get("fact_elsewhere")),
                "refusal_text": str(row.get("refusal_text") or ""),
                "hits": [chunk for chunk in (row.get("hits") or ()) if chunk not in examples],
                "shown": [chunk for chunk in (row.get("shown") or ()) if chunk not in examples],
            }
        )

    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as sink:
        for row in out_rows:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")

    report = {
        "refusals": len(refusals),
        "joined": len(out_rows),
        "no_plain_match": len(missing),
        "source_in_index": sum(1 for row in out_rows if row["source_in_index"]),
        "source_not_in_index": sum(1 for row in out_rows if not row["source_in_index"]),
        "by_split": dict(collections.Counter(row["split"] for row in out_rows)),
        "by_category": dict(collections.Counter(row["category"] for row in out_rows)),
        "example_ids": sorted(examples),
        "example_ids_dropped": dropped,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
