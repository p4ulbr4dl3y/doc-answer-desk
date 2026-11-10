"""The seam between the two halves: a searcher's window rendered into the prompt plain sends.

The decided product is an agent that finds and an answerer that writes. Each half has a stand;
what had no stand is the join. A searcher run records the fragments it handed over (`window_ids`
in the order it found them, and the text the tool returned), and this script turns that record
into rows the plain stand can read - same system prompt, same `user_message` layout, same
fragment cap the product applies when it passes the window on.

Nothing here models the model: the fragments come from a real run, the prompt comes from the
plugin, and plain is measured answering what the searcher actually produced.

    python labs/hybrid_rows.py --search-stand /tmp/eval-search/v2.jsonl \
        --rows ~/.cache/ocrrag/sft/dataset/deep-search-v1/val.jsonl \
        --out /tmp/eval-search/hybrid-v2.jsonl --max-fragments 5

Rows are written in the deep/TRL shape (`prompt`, `completion`, `meta`), because the plain
stand reads that shape: it re-derives the gold label from `meta.variant` and the window ids
from the prompt text.
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from deep_fact import fact_in
from ocrrag_core.types import Chunk, Hit
from ocrrag_lib_answer.hits import format_hits
from ocrrag_lib_answer.messages import user_message
from ocrrag_plugin_answerer_plain.settings import DEFAULT_SYSTEM_PROMPT
from table_text import normalize_tables

LOCAL_DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"
# `max_hit_chars` of the plain pipeline: what production hands the answerer per fragment.
PROD_HIT_CHARS = 3200

# The two corpora a fold can read from. v1's `eval_chunks` is a flat eval schema: one table per
# corpus version, ids unique inside it. v2's `metal_chunks` is the serving store: one table that
# holds every namespace, so an id alone is ambiguous and the filter has to name the namespace.
CHUNK_TABLES = ("eval_chunks", "metal_chunks")
CHUNK_COLUMNS = "chunk_id, document_id, text, order_idx, page_from, page_to"


def chunk_query(table: str, ns: str | None) -> tuple[str, tuple[str, ...]]:
    """Where a fragment's full text comes from, and the filter that makes the id mean one row."""
    if table not in CHUNK_TABLES:
        raise ValueError(f"unknown chunk table {table!r}, expected one of {CHUNK_TABLES}")
    if table == "metal_chunks":
        if not ns:
            raise ValueError("metal_chunks holds every namespace: --ns is required")
        return (
            f"select {CHUNK_COLUMNS} from {table} where ns = %s and chunk_id = any(%s)",
            (ns,),
        )
    return f"select {CHUNK_COLUMNS} from {table} where chunk_id = any(%s)", ()


# The tool prints `[id] document=... pages=...` and a blank line, exactly like `format_hits`.
# Matching the block start, not the id alone: an id quoted inside a sentence is not a fragment.
BLOCK = re.compile(r"^\[([0-9a-f]{16})\] document=", re.MULTILINE)


def fragments(text: str) -> list[tuple[str, str]]:
    """Split a tool observation into its blocks, in the order the model saw them.

    Everything before the first block is the tool's own header ("Новых фрагментов: 2."); it is
    not part of any fragment and a prompt that carried it would be teaching plain to read the
    searcher's commentary as evidence.
    """
    starts = [match.start() for match in BLOCK.finditer(text)]
    ids = [match.group(1) for match in BLOCK.finditer(text)]
    if not starts:
        return []
    edges = [*starts[1:], len(text)]
    return [
        (chunk_id, text[start:end].strip())
        for chunk_id, start, end in zip(ids, starts, edges, strict=False)
    ]


def load_chunks(
    ids: set[str], *, dsn: str, table: str = "eval_chunks", ns: str | None = None
) -> dict[str, Chunk]:
    """Full-length fragments by id: the corpus is the only honest source of their text.

    A tool observation is a *budgeted* view - the searcher's `max_hit_chars` cut each fragment at
    2400 characters - and plain in production reads `max_hit_chars 3200` of the chunk itself. A
    window folded from the observation hands plain half a table and blames it for refusing.
    """
    import psycopg

    found: dict[str, Chunk] = {}
    query, extra = chunk_query(table, ns)
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(query, (*extra, sorted(ids)))
        for chunk_id, document_id, text, order, page_from, page_to in cursor:
            found[chunk_id] = Chunk(
                id=chunk_id,
                document_id=document_id,
                text=text,
                order=order,
                page_from=page_from,
                page_to=page_to,
            )
    return found


def block_of(chunk: Chunk, *, max_chars: int, tables: bool = False) -> str:
    """One fragment in the deployed format: header, block-boundary cut, `(обрезано)` marker."""
    text = normalize_tables(chunk.text) if tables else chunk.text
    return format_hits(
        [Hit(chunk=chunk.model_copy(update={"text": text}), score=1.0)],
        max_chars=max_chars,
        format_tables=tables,
    )


def window(
    row: dict,
    *,
    max_fragments: int,
    chunks: dict[str, Chunk] | None = None,
    max_chars: int = PROD_HIT_CHARS,
    tables: bool = False,
) -> tuple[list[str], str]:
    """The fragments the product would pass on: the run's order, capped like `max_citations`."""
    found = fragments(str(row.get("window_text") or ""))
    order = {chunk_id: block for chunk_id, block in found}
    wanted = [chunk_id for chunk_id in (row.get("window_ids") or []) if chunk_id in order]
    # A run whose `window_ids` and text disagree would silently drop the fact: the text is what
    # the model read, so any block the list forgot is appended in the order it arrived.
    wanted.extend(chunk_id for chunk_id, _ in found if chunk_id not in wanted)
    kept = wanted[:max_fragments]
    if chunks is None:
        return kept, "\n\n".join(order[chunk_id] for chunk_id in kept)
    # The corpus wins where it has the chunk, the observation covers the rest, order untouched.
    blocks = [
        block_of(chunks[chunk_id], max_chars=max_chars, tables=tables)
        if chunk_id in chunks
        else order[chunk_id]
        for chunk_id in kept
    ]
    return kept, "\n\n".join(blocks)


def build(
    stand: list[dict],
    rows: dict[str, dict],
    *,
    max_fragments: int,
    chunks: dict[str, Chunk] | None = None,
    max_chars: int = PROD_HIT_CHARS,
    tables: bool = False,
) -> tuple[list[dict], dict]:
    """One plain row per searcher run, keyed by the question the run was asked."""
    out: list[dict] = []
    skipped = {"no_row": 0, "text_from_corpus": 0, "text_from_tool": 0}
    empty = 0
    for run in stand:
        if "error" in run:
            continue
        row = rows.get(str(run.get("query") or ""))
        if row is None:
            skipped["no_row"] += 1
            continue
        meta = row.get("meta") or {}
        kept, text = window(
            run,
            max_fragments=max_fragments,
            chunks=chunks,
            max_chars=max_chars,
            tables=tables,
        )
        if chunks is not None:
            skipped["text_from_corpus"] += sum(1 for chunk_id in kept if chunk_id in chunks)
            skipped["text_from_tool"] += sum(1 for chunk_id in kept if chunk_id not in chunks)
        # An empty handover is a row, not a skip: production passes whatever the searcher found,
        # and "plain refuses on an empty window" is half of what the hybrid number has to show.
        empty += int(not kept)
        question = str(meta.get("query") or "")
        reference = str(meta.get("reference") or "")
        # The label is a fact about the artifact the answerer is handed, not about the corpus: does
        # *this* window hold the answer? The searcher set's own flags answer a different question
        # (`search`/`stop`/`give-up` is what the corpus holds and what the searcher was given), and
        # the fold used to copy that answer into a label with the opposite meaning:
        #
        #   stop       fact_in_prompt=True, fact_elsewhere=False  ->  labelled refusal
        #   search     fact_elsewhere=True, cap may drop the source ->  labelled positive
        #
        # Both are wrong in both directions: a `stop` row whose fact survived the cap is answerable
        # (the v1 fold lost 15 such rows, the v2 one all 22 of its control rows), while a `search`
        # row whose source the five-fragment cap dropped is not (9 more in v2). Reading the folded
        # text fixes both, and it is the same rule the plain sets use: `positive` means the window
        # holds the answer, and it is checked, not assumed.
        visible = fact_in(text, reference)
        answerable = visible and not bool(meta.get("unanswerable"))
        out.append(
            {
                "prompt": [
                    {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
                    {"role": "user", "content": user_message(question, text)},
                ],
                "completion": [
                    {"role": "assistant", "content": reference if answerable else "ОТКАЗ"}
                ],
                "chat_template_kwargs": {"enable_thinking": False},
                "meta": {
                    "id": str(meta.get("id") or question),
                    "variant": "positive" if answerable else "refusal",
                    "kind": str(meta.get("kind") or "text"),
                    "document_id": str(meta.get("document_id") or ""),
                    "query": question,
                    "reference": reference,
                    "fact_elsewhere": bool(meta.get("fact_elsewhere")),
                    "fact_in_prompt": bool(meta.get("fact_in_prompt")),
                    "fact_in_window": visible,
                    "unanswerable": bool(meta.get("unanswerable")),
                    "answerable_source": str(meta.get("variant") or ""),
                    # Coverage of the folded window: the plain answerer can only answer from what
                    # it was handed, so the hybrid number has to say whether the fact survived
                    # the fold (`window_ids` holds the search order, `kept` what plain may read).
                    "source_chunk_id": str(meta.get("source_chunk_id") or "").strip("[] "),
                    "window_ids": kept,
                    "search_handoff": str(run.get("handoff") or ""),
                    "search_tool_calls": int(run.get("tool_calls") or 0),
                    "source": "hybrid",
                },
            }
        )
    return out, {**skipped, "empty_window": empty}


def load_stand(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def load_rows(path: pathlib.Path) -> dict[str, dict]:
    """One row per question, keyed by the question - the searcher set holds several per question."""
    out: dict[str, dict] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        query = str((row.get("meta") or {}).get("query") or "")
        if query and query not in out:
            out[query] = row
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--search-stand", type=pathlib.Path, required=True)
    parser.add_argument("--rows", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    # `max_citations` in the agent config: the handover carries this many fragments, so plain
    # reads this many. A bigger cap would measure a product nobody ships.
    parser.add_argument("--max-fragments", type=int, default=5)
    # Production hands plain `max_hit_chars 3200` of each chunk; the searcher's tool output is
    # budgeted at 2400, so folding from it measures a truncated table, not the join.
    parser.add_argument("--dsn", default=LOCAL_DSN, help="postgres с eval_chunks: полный текст")
    # The corpus has to be the one the stand ran against: a v2 run folded from v1 text (or the
    # other way round) answers from fragments nobody served.
    parser.add_argument(
        "--chunks-table",
        default="eval_chunks",
        choices=list(CHUNK_TABLES),
        help="откуда брать полный текст фрагмента",
    )
    parser.add_argument(
        "--ns", help="название namespace: обязателен для metal_chunks (v2-мир, ADR-0071)"
    )
    parser.add_argument("--no-corpus", action="store_true", help="фолдить текст тула как есть")
    parser.add_argument("--max-hit-chars", type=int, default=PROD_HIT_CHARS)
    parser.add_argument(
        "--normalize-tables", action="store_true", help="OCR-таблицы в строки вместо HTML"
    )
    args = parser.parse_args(argv)

    stand = load_stand(args.search_stand.expanduser())
    rows = load_rows(args.rows.expanduser())
    chunks = None
    if not args.no_corpus:
        wanted = {str(chunk_id) for run in stand for chunk_id in (run.get("window_ids") or [])}
        chunks = load_chunks(wanted, dsn=args.dsn, table=args.chunks_table, ns=args.ns)
    built, skipped = build(
        stand,
        rows,
        max_fragments=args.max_fragments,
        chunks=chunks,
        max_chars=args.max_hit_chars,
        tables=args.normalize_tables,
    )
    args.out.expanduser().parent.mkdir(parents=True, exist_ok=True)
    args.out.expanduser().write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in built)
    )
    covered = sum(
        1
        for row in built
        if row["meta"]["fact_elsewhere"]
        and row["meta"]["source_chunk_id"] in row["meta"]["window_ids"]
    )
    answerable = sum(1 for row in built if row["meta"]["variant"] == "positive")
    # Which rows the label moved, and why: the fold's own `variant` and the searcher set's are not
    # the same question, and the report has to show the difference or the label reads as the source.
    sources = collections.Counter(
        f"{row['meta'].get('answerable_source') or '?'}:{row['meta']['variant']}" for row in built
    )
    report = {
        "runs": len(stand),
        "rows": len(built),
        "answerable": answerable,
        "by_source": dict(sorted(sources.items())),
        "covered_after_fold": covered,
        "skipped": skipped,
        "max_fragments": args.max_fragments,
        "max_hit_chars": args.max_hit_chars,
        "text": "corpus" if chunks is not None else "tool",
        "tables": "normalized" if args.normalize_tables else "raw",
        "out": str(args.out),
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
