"""Score a served model against the test split: refusals, citations, latency, similarity.

The loss curve says the adapter imitates the target's tokens, not that it answers. This script
asks the served model the same questions the dataset holds, parses the reply exactly as the `plain`
plugin does (`parse_verdict`, then the text marker), and reports the four numbers that decide
whether the adapter may stand in for the provider:

- refusal confusion against the gold `refusal` flag: over-decline (refused an answerable
  question) is the expensive error, silent answer on an empty window is the dangerous one;
- citation validity: every `[id]` must exist in the window shown to the model;
- similarity to the gold answer, as a cheap regression guard, not as the goal;
- latency and tokens/s, because the point of a 1.7B is running without a provider.

Rows are appended to `--out` and skipped on re-run, so a dead server costs one resume, not a run.

    python labs/lfm3_eval.py --rows ~/.cache/ocrrag/sft/dataset/plain-v1-trl-tok2/test.jsonl \
        --endpoint http://127.0.0.1:8092 --out /tmp/lfm3-eval/q8.jsonl
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import statistics
import time
from difflib import SequenceMatcher

import httpx
from ocrrag_lib_answer.verdict import parse_verdict

CITATION = re.compile(r"\[([0-9a-f]{16})\]")
MARKER = "ОТКАЗ"


def citation_ids(text: str) -> list[str]:
    return CITATION.findall(text)


def refusal(text: str) -> tuple[str, bool]:
    """`(answer, refused)` the way the plugin reads one: structured field first, marker second."""
    parsed = parse_verdict(text)
    if parsed is not None:
        return parsed
    return text.strip(), text.strip().startswith(MARKER)


def window_ids(messages: list[dict[str, str]]) -> set[str]:
    return {cid for message in messages for cid in citation_ids(message["content"])}


def main() -> int:
    parser = argparse.ArgumentParser(prog="lfm3_eval", description=__doc__.splitlines()[0])
    parser.add_argument("--rows", required=True, help="test.jsonl from lfm3_export")
    parser.add_argument("--endpoint", required=True, help="llama-server base url, e.g. :8092")
    parser.add_argument("--out", required=True, help="jsonl sink, appended and resumed")
    parser.add_argument("--max-tokens", type=int, default=400)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--model", default="")
    # llama.cpp can hold the decoder to a grammar. For a model that was never trained to answer in
    # `{"answer", "refusal"}` this is the difference between 0 and 11 of 12 rows producing a verdict
    # at all; what it cannot buy is the judgment inside the fields.
    parser.add_argument(
        "--json-schema",
        action="store_true",
        help="ask llama-server for a grammar-constrained {answer, refusal} object",
    )
    parser.add_argument(
        "--reuse",
        action="append",
        default=[],
        help="previous output jsonl; its rows are kept instead of being asked again",
    )
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in pathlib.Path(args.rows).expanduser().read_text(encoding="utf-8").splitlines()
    ]
    if args.limit:
        rows = rows[: args.limit]
    out = pathlib.Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    # Keyed by chunk id *and* variant: the dataset deliberately holds two questions about the same
    # chunk (one answerable, one not), and keying by the chunk alone silently skipped all 25 refusal
    # rows - the metric that matters most was impossible to compute. The pair is the real identity.
    done: dict[str, dict] = {}
    sources = ([out] if out.exists() else []) + [pathlib.Path(p).expanduser() for p in args.reuse]
    for source in sources:
        for line in source.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            done[f"{record['id']}:{record['variant']}"] = record
    print(f"{len(rows)} questions, {len(done)} already answered")

    url = args.endpoint.rstrip("/") + "/v1/chat/completions"
    with out.open("a", encoding="utf-8") as sink, httpx.Client(timeout=600.0) as client:
        for index, row in enumerate(rows, 1):
            key = f"{row['meta']['id']}:{row['meta']['variant']}"
            if key in done:
                continue
            body = {
                "messages": row["prompt"],
                "max_tokens": args.max_tokens,
                "temperature": 0.0,
                "chat_template_kwargs": row["chat_template_kwargs"],
            }
            if args.model:
                body["model"] = args.model
            if args.json_schema:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "verdict",
                        "schema": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "answer": {"type": "string"},
                                "refusal": {"type": "boolean"},
                            },
                            "required": ["answer", "refusal"],
                        },
                    },
                }
            started = time.monotonic()
            reply = client.post(url, json=body)
            reply.raise_for_status()
            elapsed = time.monotonic() - started
            payload = reply.json()
            text = payload["choices"][0]["message"]["content"]
            usage = payload.get("usage") or {}
            answer, refused = refusal(text)
            gold_answer, gold_refused = refusal(row["completion"][0]["content"])
            # The gold label lives in the row, not only in its prose. v4 was exported with prose
            # targets, so parsing the gold text found no verdict and called all 45 refusal rows
            # answerable - the report then said "0/109 not answerable" and every refusal metric was
            # computed against a label that the data already carried.
            if "variant" in row.get("meta", {}):
                gold_refused = row["meta"]["variant"] == "refusal"
            seen = window_ids(row["prompt"])
            cited = citation_ids(answer)
            record = {
                "key": key,
                "id": row["meta"]["id"],
                "variant": row["meta"]["variant"],
                "kind": row["meta"]["kind"],
                "document_id": row["meta"]["document_id"],
                "question": row["prompt"][-1]["content"].split("\n")[0][:200],
                "text": text,
                "answer": answer,
                "refused": refused,
                "gold_refused": gold_refused,
                "gold_answer": gold_answer,
                "structured": parse_verdict(text) is not None,
                "cited": cited,
                "unknown_citations": [cid for cid in cited if cid not in seen],
                "similarity": round(SequenceMatcher(None, answer, gold_answer).ratio(), 4),
                "seconds": round(elapsed, 2),
                "completion_tokens": usage.get("completion_tokens"),
                "endpoint": args.endpoint,
            }
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            done[key] = record
            flag = "REFUSE" if refused else "answer"
            print(
                f"[{index}/{len(rows)}] {flag:6s} gold={'REFUSE' if gold_refused else 'answer'}"
                f" sim={record['similarity']:.2f} {elapsed:5.1f}s {record['question'][:60]}"
            )

    report(done)


def report(records: dict[str, dict]) -> None:
    items = list(records.values())
    if not items:
        return
    gold_pos = [r for r in items if not r["gold_refused"]]
    gold_neg = [r for r in items if r["gold_refused"]]
    over = [r for r in gold_pos if r["refused"]]
    answered = [r for r in gold_pos if not r["refused"]]
    caught = [r for r in gold_neg if r["refused"]]
    cited = [r for r in answered if r["cited"]]
    unknown = [r for r in items if r["unknown_citations"]]
    structured = [r for r in items if r["structured"]]
    times = sorted(r["seconds"] for r in items)
    sims = [r["similarity"] for r in answered]
    print()
    totals = f"{len(gold_pos)} answerable, {len(gold_neg)} not"
    print(f"questions            {len(items)}  ({totals})")
    print(f"structured verdict   {len(structured)}/{len(items)}")
    over_share = len(over) / max(len(gold_pos), 1)
    caught_share = len(caught) / max(len(gold_neg), 1)
    print(f"over-decline         {len(over)}/{len(gold_pos)} ({over_share:.0%})")
    print(f"refusal on empty     {len(caught)}/{len(gold_neg)} ({caught_share:.0%})")
    print(f"answered with cites  {len(cited)}/{len(answered)}")
    print(
        f"unknown citations    {len(unknown)} questions, "
        f"{sum(len(r['unknown_citations']) for r in unknown)} ids"
    )
    if sims:
        print(
            f"similarity to gold   mean {statistics.mean(sims):.2f}, "
            f"p10 {sorted(sims)[int(len(sims) * 0.1)]:.2f}"
        )
    p95 = times[max(int(len(times) * 0.95) - 1, 0)]
    print(f"latency              p50 {statistics.median(times):.1f}s, p95 {p95:.1f}s")


if __name__ == "__main__":
    raise SystemExit(main())
