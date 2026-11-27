"""Window variants without the LLM: does the evidence quote reach the model?

This is the measurement behind `docs/experiments/2026-10-30-answer-window.md`. Retrieval is
taken from a recorded predictions file (top-40 chunk ids per question), so the only thing
that changes between variants is the answerer window: per-hit truncation, the initial
context budget and the tool-result budget. Deterministic, no rerank, no model.

    uv run python docs/experiments/2026-10-30-answer-window-visibility.py \
        --dataset docs/experiments/2026-10-30-answer-metrics.dataset.jsonl \
        --predictions docs/experiments/2026-10-30-answer-metrics.predictions.jsonl \
        --namespace distill-ocr_uocr2-q4km-ru-20261028_giga_1024_f69cb4ad \
        --out docs/experiments/2026-10-30-answer-window.visibility.json

The three variants mirror the shipped algorithms: `baseline` is the old flat cut
(`text[:limit] + "..."`, whole result capped at 6000 chars), the other two are the
boundary-aware cut with the result budget shared across hits.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import psycopg

MARKER = "\n... (обрезано)"

VARIANTS: dict[str, dict[str, Any]] = {
    "baseline": {
        "max_hit_chars": 1200,
        "max_initial_hits": 8,
        "max_initial_chars": 6000,
        "max_tool_result_chars": 6000,
        "algorithm": "flat",
    },
    "2400": {
        "max_hit_chars": 2400,
        "max_initial_hits": 8,
        "max_initial_chars": 12000,
        "max_tool_result_chars": 12000,
        "algorithm": "shared",
    },
    "3200": {
        "max_hit_chars": 3200,
        "max_initial_hits": 6,
        "max_initial_chars": 20000,
        "max_tool_result_chars": 24000,
        "algorithm": "shared",
    },
}
DEFAULT_DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"
DEFAULT_NAMESPACE = "distill-ocr_uocr2-q4km-ru-20261028_giga_1024_f69cb4ad"
ROOT = Path(__file__).resolve().parents[2]


def norm(text: str) -> str:
    return " ".join(text.split())


def cut(text: str, limit: int, algorithm: str) -> str:
    if len(text) <= limit:
        return text
    if algorithm == "flat":
        return text[:limit] + "..."
    budget = limit - len(MARKER)
    if budget <= 0:
        return text[:limit]
    head = text[:budget]
    floor = max(0, budget // 2)
    position = max(head.rfind("\n"), head.rfind("</tr>"), head.rfind("</table>"))
    if position < floor:
        position = head.rfind(" ", floor)
    if position < floor:
        position = budget
    return head[:position].rstrip() + MARKER


def block(chunk: dict[str, Any], limit: int, algorithm: str) -> str:
    text = cut(chunk["text"], limit, algorithm)
    return (
        f"[{chunk['id']}] document={chunk['document_id']} "
        f"pages={chunk['page_from']}-{chunk['page_to']}\n{text}"
    )


def pack_for_reader(
    hits: Sequence[dict[str, Any]], max_per_document: int = 3
) -> list[dict[str, Any]]:
    """The core's `pack`: at most N per document, then odd ranks at the end.

    The answerer used to clip this list, so the second-best hit - rank 1, moved to the
    tail - never reached the prompt. Measured here to show what the fix recovered.
    """
    seen: dict[str, int] = {}
    kept: list[dict[str, Any]] = []
    for chunk in hits:
        count = seen.get(chunk["document_id"], 0)
        if count >= max_per_document:
            continue
        seen[chunk["document_id"]] = count + 1
        kept.append(chunk)
    front = [chunk for index, chunk in enumerate(kept) if index % 2 == 0]
    back = [chunk for index, chunk in enumerate(kept) if index % 2 == 1]
    return front + back[::-1]


def initial_context(hits: Sequence[dict[str, Any]], cfg: dict[str, Any]) -> str:
    blocks: list[str] = []
    used = 0
    for chunk in hits[: cfg["max_initial_hits"]]:
        rendered = block(chunk, cfg["max_hit_chars"], cfg["algorithm"])
        cost = len(rendered) + (2 if blocks else 0)
        if blocks and used + cost > cfg["max_initial_chars"]:
            break
        blocks.append(rendered)
        used += cost
    return "\n\n".join(blocks)


def tool_result(hits: Sequence[dict[str, Any]], cfg: dict[str, Any]) -> str:
    found = list(hits[:8])
    if not found:
        return ""
    per_hit = cfg["max_hit_chars"]
    if cfg["algorithm"] == "shared":
        per_hit = min(per_hit, max(200, cfg["max_tool_result_chars"] // len(found) - 110))
    text = "\n\n".join(block(chunk, per_hit, cfg["algorithm"]) for chunk in found)
    if len(text) > cfg["max_tool_result_chars"]:
        text = cut(text, cfg["max_tool_result_chars"], cfg["algorithm"])
    return text


def load_chunks(dsn: str, namespace: str) -> dict[str, dict[str, Any]]:
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "select chunk_id, document_id, text, page_from, page_to from eval_chunks where ns = %s",
            (namespace,),
        )
        return {
            row[0]: {
                "id": row[0],
                "document_id": row[1],
                "text": row[2],
                "page_from": row[3],
                "page_to": row[4],
            }
            for row in cur.fetchall()
        }


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def measure(
    questions: Sequence[dict[str, Any]],
    predictions: dict[str, dict[str, Any]],
    chunks: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    outcome: dict[str, dict[str, int]] = {
        name: {"first_chars": 0, "initial": 0, "tool": 0, "any": 0, "questions_all": 0}
        for name in VARIANTS
    }
    totals = {"quotes": 0, "not_retrieved": 0, "questions": 0, "answerable": 0}
    shipped = {"initial": 0, "questions_all": 0}
    unreachable: list[dict[str, Any]] = []

    for question in questions:
        if question["must_refuse"]:
            continue
        totals["questions"] += 1
        hits = [
            chunks[chunk_id]
            for chunk_id in predictions[question["id"]]["chunk_ids"]
            if chunk_id in chunks
        ]
        gold: list[tuple[int, dict[str, Any], str]] = []
        for item in question.get("evidence", []):
            needle = norm(item["quote"])
            for index, chunk in enumerate(hits):
                if needle in norm(chunk["text"]):
                    gold.append((index, chunk, needle))
                    break
            else:
                totals["not_retrieved"] += 1
        if not gold:
            continue
        totals["answerable"] += 1
        totals["quotes"] += len(gold)

        packed = pack_for_reader(hits)
        packed_initial = norm(initial_context(packed, VARIANTS["3200"]))
        shipped_flags = [needle in packed_initial for _, _, needle in gold]
        shipped["initial"] += sum(shipped_flags)
        shipped["questions_all"] += all(shipped_flags)

        for name, cfg in VARIANTS.items():
            initial = norm(initial_context(hits, cfg))
            tool = norm(tool_result(hits, cfg))
            flags: list[dict[str, bool]] = []
            for _, chunk, needle in gold:
                position = norm(chunk["text"]).find(needle)
                flags.append(
                    {
                        "first_chars": position != -1 and position < cfg["max_hit_chars"],
                        "initial": needle in initial,
                        "tool": needle in tool,
                    }
                )
            row = outcome[name]
            row["first_chars"] += sum(flag["first_chars"] for flag in flags)
            row["initial"] += sum(flag["initial"] for flag in flags)
            row["tool"] += sum(flag["tool"] for flag in flags)
            row["any"] += sum(flag["initial"] or flag["tool"] for flag in flags)
            row["questions_all"] += all(flag["initial"] or flag["tool"] for flag in flags)
            if name == "3200":
                for (index, chunk, needle), flag in zip(gold, flags, strict=True):
                    if not (flag["initial"] or flag["tool"]):
                        unreachable.append(
                            {
                                "id": question["id"],
                                "position": norm(chunk["text"]).find(needle),
                                "rank": index + 1,
                                "length": len(chunk["text"]),
                            }
                        )

    lengths = [len(chunk["text"]) for chunk in chunks.values()]
    return {
        "chunks": {
            "count": len(lengths),
            "median": statistics.median(lengths),
            "max": max(lengths),
            "over_1200": sum(1 for length in lengths if length > 1200),
            "over_2400": sum(1 for length in lengths if length > 2400),
            "over_3200": sum(1 for length in lengths if length > 3200),
        },
        "totals": totals,
        "variants": {
            name: {
                "config": VARIANTS[name],
                "first_chars": row["first_chars"] / totals["quotes"],
                "initial": row["initial"] / totals["quotes"],
                "tool": row["tool"] / totals["quotes"],
                "any": row["any"] / totals["quotes"],
                "questions_all": row["questions_all"] / totals["answerable"],
            }
            for name, row in outcome.items()
        },
        "unreachable_3200": unreachable,
        "shipped_before_fix": {
            "config": {**VARIANTS["3200"], "order": "packed (dedupe + reorder), then clip"},
            "initial": shipped["initial"] / totals["quotes"],
            "questions_all": shipped["questions_all"] / totals["answerable"],
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=ROOT / "docs/experiments/2026-10-30-answer-metrics.dataset.jsonl",
    )
    parser.add_argument(
        "--predictions",
        type=Path,
        default=ROOT / "docs/experiments/2026-10-30-answer-metrics.predictions.jsonl",
    )
    parser.add_argument("--dsn", default=DEFAULT_DSN)
    parser.add_argument("--namespace", default=DEFAULT_NAMESPACE)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    chunks = load_chunks(args.dsn, args.namespace)
    questions = read_jsonl(args.dataset)
    predictions = {row["id"]: row for row in read_jsonl(args.predictions)}
    summary = {"namespace": args.namespace, **measure(questions, predictions, chunks)}
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.out is None:
        sys.stdout.write(text + "\n")
    else:
        args.out.write_text(text + "\n", encoding="utf-8")
        sys.stdout.write(f"written {args.out}\n")


if __name__ == "__main__":
    main()
