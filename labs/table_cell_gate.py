#!/usr/bin/env python3
"""Table-cell gate: a number from a real table chunk, through the served answerer, back.

The question generator proves a cell reference exists in its chunk. That is necessary but not
sufficient: a table chunk can be unreadable markup, the answerer can pick a neighbouring row, or it
can keep the number and change the unit (`12 264,26 тыс. руб.` -> `12 264,26 млн руб.`). This gate
asks the served answerer once per selected cell, with the exact system prompt and fragment header
production uses, and scores three independent things:

* number: every figure from the reference appears in the answer (`facts.number_recall == 1`);
* label:  the cell's row/column label travels with it (`deep_fact.fact_in`);
* unit:   no measurement unit appears in the answer that is absent from the reference.

A row passes only when all three hold and the answerer did not refuse. The default set is one table
row per document plus explicitly named chunks, so `bbs-2025-01 p17` (the 10 149-token page that the
old chunker could not fit) is always exercised. Rows are appended to `--out` and skipped on re-run.

    uv run python labs/table_cell_gate.py \
        --questions data/corpus-v2/questions --chunks data/corpus-v2/chunks \
        --endpoint http://127.0.0.1:8081 --model v2 \
        --chunk 3e5fd1948712252e --out ~/.cache/ocrrag/table-cell-gate.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import statistics
import sys
import time
from collections import defaultdict

import httpx

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from deep_fact import fact_in  # noqa: E402
from facts import number_recall  # noqa: E402
from ocrrag_lib_answer import user_message  # noqa: E402
from ocrrag_lib_answer.hits import escape_structure  # noqa: E402
from ocrrag_lib_answer.verdict import parse_verdict  # noqa: E402
from ocrrag_plugin_answerer_plain import PlainSettings, served_system_prompt  # noqa: E402

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "answer": {"type": "string"},
        "refusal": {"type": "boolean"},
    },
    "required": ["answer", "refusal"],
}

# Units that change the meaning of a number. A gate that only compares digits passes
# `12 264,26 млн` for a `12 264,26 тыс.` cell, which is the exact failure this gate exists for.
UNIT_ALIASES = {
    "тыс": "thousand",
    "тысяч": "thousand",
    "млн": "million",
    "миллион": "million",
    "млрд": "billion",
    "миллиард": "billion",
    "трлн": "trillion",
    "триллион": "trillion",
    "%": "percent",
    "процент": "percent",
    "руб": "rub",
    "рубл": "rub",
    "чел": "person",
    "человек": "person",
    "шт": "piece",
    "штук": "piece",
    "га": "hectare",
    "гектар": "hectare",
    "км": "km",
    "километр": "km",
    "м2": "m2",
    "кв": "m2",
    "м3": "m3",
    "куб": "m3",
}
TOKEN = re.compile(r"[a-zа-яё0-9%]+")


def units(text: str) -> set[str]:
    found: set[str] = set()
    lowered = (text or "").lower().replace("²", "2").replace("³", "3")
    for token in TOKEN.findall(lowered):
        for alias, unit in UNIT_ALIASES.items():
            if token.startswith(alias):
                found.add(unit)
                break
    return found


def load(path: pathlib.Path) -> list[dict]:
    rows: list[dict] = []
    for file in sorted(path.glob("*.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def select(rows: list[dict], *, per_doc: int, chunks: set[str], focus_docs: set[str]) -> list[dict]:
    table = [row for row in rows if row.get("kind") == "table" and row.get("accepted")]
    by_doc: dict[str, list[dict]] = defaultdict(list)
    for row in table:
        by_doc[row["doc_id"]].append(row)

    picked: dict[str, dict] = {}
    for doc_id, group in sorted(by_doc.items()):
        for row in group[:per_doc]:
            picked[f"{row['chunk_id']}:{row['question']}"] = row
        if doc_id in focus_docs:
            for row in group:
                picked[f"{row['chunk_id']}:{row['question']}"] = row
    for row in table:
        if row["chunk_id"] in chunks:
            picked[f"{row['chunk_id']}:{row['question']}"] = row
    return list(picked.values())


def ask(
    client: httpx.Client,
    endpoint: str,
    model: str,
    system: str,
    query: str,
    chunk: dict,
    max_tokens: int,
) -> dict:
    shown = (
        f"[{chunk['chunk_id']}] document={chunk['document_id']} "
        f"pages={chunk['page_from']}-{chunk['page_to']}\n{escape_structure(chunk['text'])}"
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_message(query, shown)},
    ]
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "verdict", "schema": SCHEMA},
        },
    }
    started = time.monotonic()
    reply = client.post(endpoint.rstrip("/") + "/v1/chat/completions", json=body)
    elapsed = time.monotonic() - started
    reply.raise_for_status()
    payload = reply.json()
    text = payload["choices"][0]["message"]["content"]
    parsed = parse_verdict(text)
    answer, refused = parsed if parsed is not None else (text.strip(), False)
    return {
        "text": text,
        "answer": answer,
        "refused": refused,
        "seconds": round(elapsed, 2),
        "usage": payload.get("usage") or {},
    }


def score(record: dict, reference: str) -> dict:
    answer = record["answer"]
    recall = number_recall(reference, answer, record["question"])
    ref_units = units(reference)
    ans_units = units(answer)
    number_ok = recall is not None and recall == 1.0
    label_ok = fact_in(answer, reference)
    unit_ok = not (ref_units - ans_units)
    return {
        "number_recall": recall,
        "number_ok": number_ok,
        "label_ok": label_ok,
        "unit_ok": unit_ok,
        "units": sorted(ref_units),
        "answer_units": sorted(ans_units),
        "pass": number_ok and label_ok and unit_ok and not record["refused"],
    }


def report(records: list[dict]) -> None:
    if not records:
        print("no rows")
        return
    passed = [r for r in records if r["score"]["pass"]]
    print(
        f"\n== table-cell gate: {len(passed)}/{len(records)} pass "
        f"({len(passed) / len(records):.1%})"
    )
    print(f"  number ok  {sum(r['score']['number_ok'] for r in records)}/{len(records)}")
    print(f"  label ok   {sum(r['score']['label_ok'] for r in records)}/{len(records)}")
    print(f"  unit ok    {sum(r['score']['unit_ok'] for r in records)}/{len(records)}")
    print(f"  refused    {sum(r['record']['refused'] for r in records)}/{len(records)}")
    print(f"  seconds    p50 {statistics.median(r['record']['seconds'] for r in records):.1f}s")
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in records:
        groups[row["category"] or "unlabelled"].append(row)
    print("  category             rows  pass  number  label  unit")
    for name in sorted(groups):
        group = groups[name]
        print(
            f"  {name:20s} {len(group):5d} {sum(r['score']['pass'] for r in group):5d} "
            f"{sum(r['score']['number_ok'] for r in group):6d} "
            f"{sum(r['score']['label_ok'] for r in group):6d} "
            f"{sum(r['score']['unit_ok'] for r in group):5d}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(prog="table_cell_gate", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--questions", type=pathlib.Path, default=pathlib.Path("data/corpus-v2/questions")
    )
    parser.add_argument(
        "--chunks", type=pathlib.Path, default=pathlib.Path("data/corpus-v2/chunks")
    )
    parser.add_argument("--endpoint", default="http://127.0.0.1:8081")
    parser.add_argument("--model", default="v2")
    parser.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("~/.cache/ocrrag/table-cell-gate.jsonl")
    )
    parser.add_argument("--per-doc", type=int, default=1)
    parser.add_argument("--chunk", action="append", default=[], help="chunk id to exercise in full")
    parser.add_argument(
        "--focus-doc", action="append", default=[], help="doc id: all its table rows"
    )
    parser.add_argument("--max-tokens", type=int, default=400)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--min-pass", type=float, default=0.8)
    args = parser.parse_args()

    questions = load(args.questions)
    chunks = {row["chunk_id"]: row for row in load(args.chunks) if "chunk_id" in row}
    selected = select(
        questions, per_doc=args.per_doc, chunks=set(args.chunk), focus_docs=set(args.focus_doc)
    )
    if args.limit:
        selected = selected[: args.limit]

    out = args.out.expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    done: dict[str, dict] = {}
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                done[row["key"]] = row

    system = served_system_prompt(PlainSettings(json_verdict=True))
    with httpx.Client(timeout=600.0) as client, out.open("a", encoding="utf-8") as sink:
        for index, question in enumerate(selected, 1):
            chunk = chunks.get(question["chunk_id"])
            if chunk is None:
                print(f"[{index}/{len(selected)}] missing chunk {question['chunk_id']}", flush=True)
                continue
            key = hashlib.sha1(
                f"{question['chunk_id']}:{question['question']}".encode()
            ).hexdigest()[:16]
            if key in done:
                continue
            try:
                record = ask(
                    client,
                    args.endpoint,
                    args.model,
                    system,
                    question["question"],
                    chunk,
                    args.max_tokens,
                )
            except (httpx.HTTPError, KeyError, ValueError) as error:
                record = {
                    "text": "",
                    "answer": "",
                    "refused": False,
                    "seconds": 0.0,
                    "error": str(error),
                    "usage": {},
                }
            scored = score({**record, "question": question["question"]}, question["reference"])
            if "error" in record:
                scored["pass"] = False
            row = {
                "key": key,
                "chunk_id": question["chunk_id"],
                "doc_id": question["doc_id"],
                "category": question.get("category"),
                "question": question["question"],
                "reference": question["reference"],
                "chunk_chars": len(chunk["text"]),
                "record": record,
                "score": scored,
            }
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()
            done[key] = row
            print(
                f"[{index}/{len(selected)}] {'PASS' if scored['pass'] else 'FAIL'} "
                f"{question['chunk_id']} {record['seconds']:.1f}s "
                f"n={scored['number_ok']} l={scored['label_ok']} u={scored['unit_ok']} "
                f"{question['question'][:60]}",
                flush=True,
            )

    result = list(done.values())
    report(result)
    passed = sum(1 for row in result if row["score"]["pass"])
    return 0 if result and passed / len(result) >= args.min_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
