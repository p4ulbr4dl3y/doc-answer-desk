"""Salvage the samples the judge rejected: nothing paid for is thrown away.

A negative can be rejected three ways, and none of them is garbage:

  ambiguous - the judge said the substituted window still answers the question. Either the
              judge is right (then the window is a *positive from an unexpected document*,
              worth as much as a normal positive) or it is wrong (then the window is a hard
              negative). The window text is on disk, so both readings stay decidable later
              without paying for retrieval again.
  duplicate - another chunk in the window states the same fact: a legitimate positive whose
              citation must point at the *other* chunk. That is a citation-discipline sample.
  asked but not refused - the judge said the fact is absent, the model answered anyway. One
              of the two is wrong; the record keeps the model's answer as the target and a
              stricter judge is asked for a quote, which can be checked, unlike a vote.

Everything is rebuilt from the run directory: `windows.jsonl` holds the fragments with their
scores and ranks, so a repair re-asks the same question against the same window - no
retrieval, no GPU contention with a running build. Results are appended to
`records.repaired.jsonl`; the originals are never rewritten.

    uv run python labs/sft_repair.py --run <dir> --report
    uv run python labs/sft_repair.py --run <dir> --salvage --adjudicate
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
from pathlib import Path
from typing import Any

import psycopg
import sft_cache
import sft_rig
import sft_runs
from ocrrag_core import Hit, load_spec
from ocrrag_core.pipeline import Pipeline
from ocrrag_core.types import Chunk
from sft_build import Builder, contains, extract_json

ADJUDICATE_PROMPT = """Ты проверяешь, есть ли в фрагментах конкретный факт.

Ищи именно этот факт: %s
Вопрос, на который он должен отвечать: %s

Ответь строго JSON:
{"fact_present": true|false, "quote": "строка из фрагмента, где факт есть, или пусто"}
"""


def load_records(run: Path, name: str = "records.jsonl") -> list[dict[str, Any]]:
    path = run / name
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a line cut by a kill is not a record
    return out


def load_windows(run: Path) -> dict[str, dict[str, Any]]:
    return {window["chunk_id"]: window for window in load_records(run, "windows.jsonl")}


def orders(chunk_ids: list[str]) -> dict[str, int]:
    """`order` is not in windows.jsonl, and rebuilding a chunk without it is a guess."""
    if not chunk_ids:
        return {}
    with psycopg.connect(sft_rig.DSN) as connection, connection.cursor() as cursor:
        cursor.execute(
            f"select chunk_id, order_idx from {sft_rig.TABLE} where chunk_id = any(%s)",
            (chunk_ids,),
        )
        return dict(cursor.fetchall())


def hits_of(window: dict[str, Any], where: dict[str, int]) -> list[Hit]:
    return [
        Hit(
            chunk=Chunk(
                id=item["chunk_id"],
                document_id=item["document_id"],
                text=item["text"],
                order=where.get(item["chunk_id"], 0),
                page_from=item["page_from"],
                page_to=item["page_to"],
            ),
            score=item["score"],
            score_kind=item["score_kind"],
        )
        for item in window["hits"]
    ]


def _append(sink: Path, payload: dict[str, Any]) -> None:
    with sink.open("a", encoding="utf-8") as out:
        out.write(json.dumps(payload, ensure_ascii=False) + "\n")


def report(records: list[dict[str, Any]], windows: dict[str, dict[str, Any]]) -> None:
    negatives = [r for r in records if r["meta"]["variant"] != "positive"]
    classes = collections.Counter(r["meta"]["variant"] for r in negatives)
    answered = [
        r
        for r in negatives
        if r["meta"].get("asked") and not r["checks"].get("refused_as_expected")
    ]
    joined = sum(1 for r in negatives if r["meta"]["chunk_id"] in windows)
    print(f"records {len(records)}, negatives {len(negatives)}: {dict(classes)}")
    print(f"windows joined: {joined}/{len(negatives)}")
    print(f"salvageable (ambiguous + duplicate): {classes['ambiguous'] + classes['duplicate']}")
    print(f"answered instead of refusing: {len(answered)}")
    for record in answered[:5]:
        print(f"  {record['meta']['chunk_id'][:8]} q={record['question'][:70]!r}")
        print(f"    a={record['target']['text'][:110]!r}")


async def salvage(
    pipeline: Pipeline,
    builder: Builder,
    records: list[dict[str, Any]],
    windows: dict[str, dict[str, Any]],
    sink: Path,
) -> int:
    targets = [r for r in records if r["meta"]["variant"] in ("ambiguous", "duplicate")]
    if not targets:
        print("  nothing to salvage")
        return 0
    where = orders(
        sorted(
            {
                item["chunk_id"]
                for record in targets
                for item in windows[record["meta"]["chunk_id"]]["hits"]
            }
        )
    )
    for record in targets:
        window = windows[record["meta"]["chunk_id"]]
        hits = hits_of(window, where)
        with sft_runs.tag(f"repair:{record['meta']['chunk_id']}"):
            answer = await pipeline.ask(record["question"], hits=hits)
        messages, shown = builder.messages(record["question"], hits)
        _append(
            sink,
            {
                "meta": record["meta"]
                | {
                    "variant": f"positive-{record['meta']['variant']}",
                    "repaired_from": record["meta"]["variant"],
                    "judge_original": record["meta"].get("judge_answerable"),
                    "asked": True,
                },
                "question": record["question"],
                "reference": record["reference"],
                "messages": messages,
                "target": {
                    "text": answer.text,
                    "refused": answer.refused,
                    "citations": [c.chunk_id for c in answer.citations],
                },
                "checks": {
                    "source_in_window": record["meta"]["chunk_id"] in shown,
                    "fact_in_answer": contains(answer.text, record["reference"]),
                    "ref_in_shown_text": any(
                        contains(hit.chunk.text, record["reference"]) for hit in hits
                    ),
                },
                "usage": builder.usage_of(answer.attrs or {}),
                "reasoning": None,
                "repaired": True,
            },
        )
        print(
            f"  {record['meta']['chunk_id'][:8]} {record['meta']['variant']:9} -> "
            f"refused={answer.refused!s:5} cites={len(answer.citations)} "
            f"{answer.text[:60]!r}"
        )
    return len(targets)


async def adjudicate(
    builder: Builder,
    records: list[dict[str, Any]],
    windows: dict[str, dict[str, Any]],
    sink: Path,
) -> int:
    """Ask for the quote, not a yes/no: a quote can be checked against the window."""
    targets = [
        r for r in records if r["meta"].get("asked") and not r["checks"].get("refused_as_expected")
    ]
    where = orders(
        sorted(
            {
                item["chunk_id"]
                for record in targets
                for item in windows[record["meta"]["chunk_id"]]["hits"]
            }
        )
    )
    for record in targets:
        window = windows[record["meta"]["chunk_id"]]
        shown = builder.shown_text(hits_of(window, where))
        with sft_runs.tag(f"adjudicate:{record['meta']['chunk_id']}"):
            reply = await builder.teacher.complete(
                [
                    {"role": "system", "content": "Ты - строгий проверяющий."},
                    {
                        "role": "user",
                        "content": ADJUDICATE_PROMPT % (record["reference"], record["question"])
                        + f"\nФрагменты:\n{shown}",
                    },
                ],
                max_tokens=200,
            )
        try:
            verdict = extract_json(reply.content)
        except (ValueError, json.JSONDecodeError):
            verdict = {"fact_present": None, "quote": ""}
        quote = str(verdict.get("quote") or "")
        label = "judge-wrong" if verdict.get("fact_present") else "model-wrong"
        _append(
            sink,
            {
                "meta": record["meta"] | {"variant": "adjudicated", "label": label},
                "question": record["question"],
                "reference": record["reference"],
                "target": record["target"],
                "checks": record["checks"],
                "adjudication": {
                    "fact_present": verdict.get("fact_present"),
                    "quote": quote[:400],
                    "quote_is_real": bool(quote) and contains(shown, quote),
                },
            },
        )
        print(
            f"  {record['meta']['chunk_id'][:8]} {label:11} "
            f"quote_real={bool(quote) and contains(shown, quote)}"
        )
    return len(targets)


async def main() -> int:
    parser = argparse.ArgumentParser(prog="sft_repair", description=__doc__.splitlines()[0])
    parser.add_argument("--run", required=True, help="run directory to repair")
    parser.add_argument("--report", action="store_true", help="count the classes, call nothing")
    parser.add_argument("--salvage", action="store_true", help="re-answer rejected negatives")
    parser.add_argument(
        "--adjudicate", action="store_true", help="quote-check the negatives the model answered"
    )
    parser.add_argument("--limit", type=int, default=0, help="read only the first N records")
    args = parser.parse_args()

    run_dir = Path(args.run).expanduser()
    records = load_records(run_dir)
    windows = load_windows(run_dir)
    report(records, windows)
    if args.report or not (args.salvage or args.adjudicate):
        return 0
    if args.limit:
        records = records[: args.limit]

    sink = run_dir / "records.repaired.jsonl"
    sft_cache.install()
    spec = load_spec(sft_rig.render_spec())
    async with await Pipeline.build(spec, sft_rig.registry()) as pipeline:
        builder = Builder(spec, pipeline)
        builder.titles = sft_rig.document_titles(next(iter(windows.values()))["ns"])
        if args.salvage:
            print("salvage:")
            print(f"  {await salvage(pipeline, builder, records, windows, sink)} considered")
        if args.adjudicate:
            print("adjudicate:")
            print(f"  {await adjudicate(builder, records, windows, sink)} considered")
        await builder.teacher.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
