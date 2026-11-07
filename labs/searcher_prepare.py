"""Prepare plain refusals for the searcher collector.

The searcher is only ever called after the plain answerer refused. This pass turns the
plain SFT records into the question file the collector reads, and puts every question in
exactly one of the three buckets from `docs/plans/searcher-dataset-from-refusals.md`:

* `fact-in-window`  - the plain window held the fact and plain still refused; the searcher
                      must stop with no search at all;
* `fact-elsewhere`  - the fact is in the corpus but was not in the plain window; the
                      searcher must search;
* `corpus-empty`    - the question's own document is removed from the world; the searcher
                      must give up.

The bucket is decided from the recorded data, not from `fact_elsewhere`: that flag only
says "the fact was not in the plain window", and on the stand it was repeatedly read as
"the corpus is empty". A question is kept only when its `source_chunk_id` resolves in the
target namespace and its reference is literally in that chunk; otherwise `coverage` is
impossible by construction and the row teaches an impossible action.

The plain synthetic refusals store the exact substituted window in `meta.substituted`.
`positive-refused` rows store the positive window in `windows.jsonl`; those are the 30-ish
real "plain refused although the fact was in front of it" cases. Both are preserved:
the first is the bulk `fact-elsewhere` source, the second is the valuable
`fact-in-window` source.

    .venv/bin/python labs/searcher_prepare.py \\
        --plain-run ~/.cache/ocrrag/colab-backup \\
        --out ~/.cache/ocrrag/searcher/refusals
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg

from sft_build import contains

DSN = os.environ.get("OCRRAG_DSN", "postgresql://yegor@127.0.0.1:5432/ocrrag")
TABLE = os.environ.get("OCRRAG_NS_TABLE", "metal_chunks")
NS_SUFFIX = os.environ.get("OCRRAG_NS_SUFFIX", "ba85939c")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def merge_records(paths: list[Path]) -> list[dict[str, Any]]:
    """One record per id; later snapshots win, but a damaged later line never wins."""
    by_id: dict[str, dict[str, Any]] = {}
    for path in paths:
        for row in read_jsonl(path):
            key = str(row.get("id") or "")
            if not key:
                continue
            old = by_id.get(key)
            if old is None or len(json.dumps(row, ensure_ascii=False)) >= len(
                json.dumps(old, ensure_ascii=False)
            ):
                by_id[key] = row
    return list(by_id.values())


def merge_windows(paths: list[Path]) -> dict[str, dict[str, Any]]:
    """One window per chunk: the latest snapshot of the same deterministic window wins."""
    by_chunk: dict[str, dict[str, Any]] = {}
    for path in paths:
        for row in read_jsonl(path):
            chunk = str(row.get("chunk_id") or "")
            if not chunk:
                continue
            old = by_chunk.get(chunk)
            if old is None or str(row.get("ts") or "") >= str(old.get("ts") or ""):
                by_chunk[chunk] = row
    return by_chunk


def window_ids(window: dict[str, Any]) -> list[str]:
    return [
        str(hit.get("chunk_id") or "") for hit in window.get("hits") or () if hit.get("chunk_id")
    ]


def load_corpus(chunks: set[str]) -> dict[str, dict[str, Any]]:
    """Only the chunks the questions came from; a full table scan buys nothing."""
    if not chunks:
        return {}
    out: dict[str, dict[str, Any]] = {}
    with psycopg.connect(DSN) as connection, connection.cursor() as cursor:
        cursor.execute(
            f"select chunk_id, document_id, text from {TABLE} "
            "where right(ns, 8) = %s and chunk_id = any(%s)",
            (NS_SUFFIX, sorted(chunks)),
        )
        for chunk_id, document_id, text in cursor.fetchall():
            out[str(chunk_id)] = {"document_id": str(document_id), "text": str(text)}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="searcher_prepare", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--plain-run", action="append", default=[], help="run dir with records/windows"
    )
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--corpus-empty-share", type=float, default=0.15)
    parser.add_argument("--corpus-empty-limit", type=int, default=180)
    args = parser.parse_args(argv)

    runs = [Path(p).expanduser() for p in args.plain_run]
    if not runs:
        parser.error("at least one --plain-run is required")
    records = merge_records([run / "records.jsonl" for run in runs])
    windows = merge_windows([run / "windows.jsonl" for run in runs])
    corpus = load_corpus({str((row.get("meta") or {}).get("chunk_id") or "") for row in records})

    rows: list[dict[str, Any]] = []
    dropped: collections.Counter[str] = collections.Counter()
    for record in records:
        meta = record.get("meta") or {}
        target = record.get("target") or {}
        variant = str(meta.get("variant") or "")
        refused = bool(target.get("refused"))
        if not refused and variant == "positive":
            # A positive window is not a refusal, but it is the cleanest possible
            # fact-in-window example: the plain pass read the chunk and answered. If a
            # searcher is ever invoked on that state, the only correct move is a stop.
            # Kept only when the source chunk itself was in the recorded window.
            source = str(meta.get("chunk_id") or "")
            reference = str(record.get("reference") or "")
            if (
                source not in corpus
                or not reference
                or not contains(corpus[source]["text"], reference)
            ):
                dropped["positive_reference_not_in_source"] += 1
                continue
            window = windows.get(source)
            hit_ids = window_ids(window) if window else []
            if source not in hit_ids:
                dropped["positive_source_not_in_window"] += 1
                continue
            rows.append(
                {
                    "id": str(record.get("id") or f"{source}:positive"),
                    "query": str(record.get("question") or ""),
                    "split": str(meta.get("split") or "train"),
                    "bucket": "fact-in-window",
                    "variant": "positive",
                    "category": str(meta.get("category") or "positive"),
                    "document_id": str(meta.get("document_id") or ""),
                    "reference": reference,
                    "source_chunk_id": source,
                    "source_in_index": True,
                    "ref_in_source": True,
                    "fact_in_window": True,
                    "fact_elsewhere": False,
                    "refusal_text": "",
                    "window_ids": [source, *(item for item in hit_ids if item != source)],
                    "hits": [source, *(item for item in hit_ids if item != source)],
                    "shown": [source, *(item for item in hit_ids if item != source)],
                }
            )
            continue
        if not refused or variant not in {"refusal", "positive-refused"}:
            dropped["not_a_refusal"] += 1
            continue
        source = str(meta.get("chunk_id") or "")
        reference = str(record.get("reference") or "")
        if source not in corpus:
            dropped["source_not_in_index"] += 1
            continue
        if not reference or not contains(corpus[source]["text"], reference):
            dropped["reference_not_in_source"] += 1
            continue
        if str(corpus[source]["document_id"]) != str(meta.get("document_id") or ""):
            dropped["document_mismatch"] += 1
            continue

        if variant == "positive-refused":
            window = windows.get(source)
            hit_ids = window_ids(window) if window else []
            fact_in_window = bool(meta.get("ref_in_window")) and source in hit_ids
            bucket = "fact-in-window" if fact_in_window else "fact-elsewhere"
            if fact_in_window:
                # The served initial window is two hits. A fact-in-window stop is only
                # learnable if its own chunk is the one shown first.
                hit_ids = [source, *(item for item in hit_ids if item != source)]
        else:
            hit_ids = [str(item) for item in meta.get("substituted") or () if item]
            fact_in_window = False
            bucket = "fact-elsewhere"
        if not hit_ids:
            dropped["no_window"] += 1
            continue

        rows.append(
            {
                "id": str(record.get("id") or f"{source}:{variant}"),
                "query": str(record.get("question") or ""),
                "split": str(meta.get("split") or "train"),
                "bucket": bucket,
                "variant": variant,
                "category": str(meta.get("category") or ""),
                "document_id": str(meta.get("document_id") or ""),
                "reference": reference,
                "source_chunk_id": source,
                "source_in_index": True,
                "ref_in_source": True,
                "fact_in_window": fact_in_window,
                "fact_elsewhere": not fact_in_window,
                "refusal_text": str(target.get("text") or ""),
                "window_ids": hit_ids,
                "hits": hit_ids,
                "shown": hit_ids,
            }
        )

    # A question repeated in several plain legs is one question. The key is the normalised
    # text, not the id: the same question can be born from two editions of a document.
    # One question, one bucket. A positive window and a refusal can be born from the same
    # chunk; the refusal is the harder and more valuable example, so it wins. Without this
    # ordering the positives, written first, swallowed the entire `fact-elsewhere` bucket.
    priority = {"positive-refused": 0, "refusal": 1, "positive": 2}
    rows.sort(key=lambda row: (priority.get(str(row["variant"]), 9), row["id"]))
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        key = " ".join(row["query"].lower().split())
        if not key or key in seen:
            dropped["duplicate_question"] += 1
            continue
        seen.add(key)
        unique.append(row)

    fact_in_window = [row for row in unique if row["bucket"] == "fact-in-window"]
    elsewhere = [row for row in unique if row["bucket"] == "fact-elsewhere"]
    # The empty world is a separate run: the source document is excluded there, so the
    # question must not also be trained as a normal search row. A deterministic slice keeps
    # the bucket reproducible and ties it to a document, not to run order.
    target = min(args.corpus_empty_limit, max(0, round(len(unique) * args.corpus_empty_share)))
    empty: list[dict[str, Any]] = []
    for row in elsewhere:
        if len(empty) >= target:
            break
        empty.append(
            {
                **row,
                "bucket": "corpus-empty",
                "unanswerable": True,
                "fact_elsewhere": False,
                "fact_in_window": False,
                # No prior window: this is a fresh world where the document never existed.
                "window_ids": [],
                "hits": [],
                "shown": [],
            }
        )
    empty_ids = {row["id"] for row in empty}
    elsewhere = [row for row in elsewhere if row["id"] not in empty_ids]

    # A paired counterfactual: the same question, with its own source chunk put into the
    # initial window. The prompt differs (the fact is visible), the target differs (stop,
    # not search), and no teacher is needed because the stop is fixed by construction.
    # Without this pair the stop family is only the 9 refusals where plain refused on a
    # covering window - too rare to learn "stop when the window is ready".
    paired = [
        {
            **row,
            "id": f"{row['id']}:window",
            "bucket": "fact-in-window",
            "variant": "paired",
            "fact_in_window": True,
            "fact_elsewhere": False,
            "refusal_text": "",
            "window_ids": [row["source_chunk_id"]],
            "hits": [row["source_chunk_id"]],
            "shown": [row["source_chunk_id"]],
        }
        for row in elsewhere
    ]
    fact_in_window.extend(paired)

    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    for name, part in (
        ("all.jsonl", fact_in_window + elsewhere + empty),
        ("fact-in-window.jsonl", fact_in_window),
        (
            "fact-in-window-plain-refusals.jsonl",
            [r for r in fact_in_window if r["variant"] == "positive-refused"],
        ),
        ("fact-elsewhere.jsonl", elsewhere),
        ("corpus-empty.jsonl", empty),
    ):
        with (out / name).open("w", encoding="utf-8") as sink:
            for row in part:
                sink.write(json.dumps(row, ensure_ascii=False) + "\n")

    counts = collections.Counter(row["bucket"] for row in fact_in_window + elsewhere + empty)
    report = {
        "plain_runs": [str(run) for run in runs],
        "records_seen": len(records),
        "questions_kept": len(fact_in_window) + len(elsewhere) + len(empty),
        "buckets": dict(counts),
        "fact_in_window_by_variant": dict(
            collections.Counter(row["variant"] for row in fact_in_window)
        ),
        "documents": len({row["document_id"] for row in fact_in_window + elsewhere + empty}),
        "splits": dict(
            collections.Counter(row["split"] for row in fact_in_window + elsewhere + empty)
        ),
        "dropped": dict(dropped),
        "window_sizes": {
            "fact-in-window": sorted({len(row["window_ids"]) for row in fact_in_window}),
            "fact-elsewhere": sorted({len(row["window_ids"]) for row in elsewhere})[:10],
        },
        "namespace_suffix": NS_SUFFIX,
        "table": TABLE,
        "dsn": DSN,
    }
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
