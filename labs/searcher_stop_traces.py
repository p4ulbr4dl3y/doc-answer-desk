"""Make the deterministic fact-in-window traces: the answer is already in the prompt.

The searcher's stop is not a text answer. When the plain window already holds the source
chunk, the only correct action is `finish_search({"found": true})`, and no teacher has to
be asked for it. This keeps the stop family large without spending GPU calls on a target
that is fixed by the question.

The prompt is the served one: `AgentSettings(mode="search")`, `select_hits` and
`user_message` from the plugin, the source chunk ordered first so the two-hit initial
window actually shows it. The trace shape is the plugin's own, so the ordinary cutter in
`deep_search_rows.py` reads it like any collected trace and does not need a special case.

    .venv/bin/python labs/searcher_stop_traces.py \\
        --questions ~/.cache/ocrrag/searcher/refusals/fact-in-window.jsonl \\
        --out ~/.cache/ocrrag/searcher/traces/fact-in-window.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
from typing import Any

import psycopg

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from deep_search_rows import finish_call
from ocrrag_core import Chunk, Hit, PriorAttempt
from ocrrag_lib_answer import select_hits, user_message
from ocrrag_plugin_answerer_agent.settings import AgentSettings

DSN = "postgresql://yegor@127.0.0.1:5432/ocrrag"
TABLE = "metal_chunks"


def read_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def chunks(cursor: psycopg.Cursor, table: str, ns: str, ids: list[str]) -> dict[str, Chunk]:
    out: dict[str, Chunk] = {}
    for start in range(0, len(ids), 400):
        batch = ids[start : start + 400]
        cursor.execute(
            f"select chunk_id, document_id, text, page_from, page_to, order_idx "
            f"from {table} where right(ns, 8) = %s and chunk_id = any(%s)",
            (ns, batch),
        )
        for chunk_id, document_id, text, page_from, page_to, order_idx in cursor.fetchall():
            out[str(chunk_id)] = Chunk(
                id=str(chunk_id),
                document_id=str(document_id),
                text=str(text),
                order=int(order_idx),
                page_from=int(page_from),
                page_to=int(page_to),
            )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="searcher_stop_traces", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--questions", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--dsn", default=DSN)
    parser.add_argument("--table", default=TABLE)
    parser.add_argument("--ns", default="ba85939c")
    parser.add_argument("--index-hash", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--template", required=True)
    parser.add_argument("--spec-sha", default="")
    parser.add_argument("--search-k", type=int, default=6)
    parser.add_argument("--max-initial-hits", type=int, default=2)
    parser.add_argument("--max-initial-chars", type=int, default=4000)
    parser.add_argument("--max-hit-chars", type=int, default=2400)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

    settings = AgentSettings(
        mode="search",
        search_k=args.search_k,
        max_initial_hits=args.max_initial_hits,
        max_initial_chars=args.max_initial_chars,
        max_hit_chars=args.max_hit_chars,
    )
    template = pathlib.Path(args.template).expanduser()
    template_sha = hashlib.sha256(template.read_bytes()).hexdigest()
    questions = read_jsonl(pathlib.Path(args.questions).expanduser())
    if args.limit:
        questions = questions[: args.limit]

    wanted: list[str] = []
    for row in questions:
        wanted.extend(str(item) for item in row.get("window_ids") or ())
    with psycopg.connect(args.dsn) as connection, connection.cursor() as cursor:
        by_id = chunks(cursor, args.table, args.ns, list(dict.fromkeys(wanted)))

    out: list[dict[str, Any]] = []
    missing = 0
    for row in questions:
        source = str(row.get("source_chunk_id") or "")
        if source not in by_id:
            missing += 1
            continue
        ids = [str(item) for item in row.get("window_ids") or ()]
        ids = [source, *(item for item in ids if item != source)]
        hits = [
            Hit(chunk=by_id[item], score=0.0, score_kind="other", source="prior")
            for item in ids
            if item in by_id
        ]
        if not hits:
            missing += 1
            continue
        selection = select_hits(
            hits,
            max_hits=settings.max_initial_hits,
            max_hit_chars=settings.max_hit_chars,
            max_chars=settings.max_initial_chars,
        )
        shown_text, shown = selection.text, list(selection.hits)
        prior = (
            PriorAttempt(
                refusal_text=str(row.get("refusal_text") or ""),
                chunk_ids=tuple(hit.chunk.id for hit in shown),
            )
            if row.get("refusal_text")
            else None
        )
        system = settings.search_prompt
        if prior is not None:
            system += f"\n\n{settings.search_recovery_prompt}"
            system += f"\n\nУже показанные chunk_id ({len(prior.chunk_ids)}): " + ", ".join(
                prior.chunk_ids
            )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_message(str(row["query"]), shown_text, prior)},
            finish_call(True, seed=str(row["id"])),
        ]
        out.append(
            {
                "id": str(row["id"]),
                "query": str(row["query"]),
                "split": str(row.get("split") or ""),
                "variant": str(row.get("variant") or ""),
                "category": str(row.get("category") or ""),
                "bucket": str(row.get("bucket") or "fact-in-window"),
                "fact_in_window": True,
                "fact_elsewhere": False,
                "unanswerable": False,
                "messages": messages,
                "searches": [],
                "limits": {"search_k": args.search_k},
                "meta": {
                    "namespace": args.namespace,
                    "index_hash": args.index_hash,
                    "template_sha256": template_sha,
                    "spec_sha256": args.spec_sha,
                    "synthetic": "fact-in-window",
                },
            }
        )

    out_path = pathlib.Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as sink:
        for record in out:
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
    report = {
        "questions": len(questions),
        "traces": len(out),
        "missing_chunks": missing,
        "template_sha256": template_sha,
        "index_hash": args.index_hash,
        "namespace": args.namespace,
        "out": str(out_path),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
