"""Deterministic reliability metrics over eval predictions.

Reads the harness predictions and answer rows, adds metrics the current registry does not
carry (numeric exactness, grounded numbers, retrieval depth at the answer window), and
reports every slice with a bootstrap CI. No model, no heuristic acceptance threshold: the
numbers are descriptive, the gate thresholds live in the report.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
from collections import defaultdict
from pathlib import Path

import psycopg

DEFAULT_NS = "ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_2b02488c"
NUM = re.compile(r"(?<![\w])[-−]?\d+(?:[.,]\d+)?")
# A citation is a hash, not a number the answer claims. Strip markers before parsing.
MARKER = re.compile(r"\[[^\[\]\s]+\]")
WORD = re.compile(r"\w+", re.UNICODE)
PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def norm(text: str) -> str:
    text = text.lower().replace("ё", "е").replace("−", "-")
    return " ".join(PUNCT.sub(" ", text).split())


def numbers(text: str) -> list[str]:
    out: list[str] = []
    text = MARKER.sub(" ", text)
    for raw in NUM.findall(text.replace("\u00a0", " ").replace("\u202f", " ")):
        raw = raw.replace(",", ".")
        if raw.startswith("-"):
            raw = raw[1:]
        try:
            value = float(raw)
        except ValueError:
            continue
        out.append(f"{value:.10g}")
    return out


def f1(answer: str, reference: str) -> float:
    gold = WORD.findall(norm(reference))
    got = WORD.findall(norm(answer))
    if not gold or not got:
        return 0.0
    common = 0
    left = defaultdict(int)
    for token in gold:
        left[token] += 1
    for token in got:
        if left[token]:
            left[token] -= 1
            common += 1
    if not common:
        return 0.0
    precision, recall = common / len(got), common / len(gold)
    return 2 * precision * recall / (precision + recall)


def category(row: dict) -> str:
    evidence = row.get("evidence") or []
    return evidence[0]["document_id"].split("__")[0] if evidence else row.get("type", "")


def ci(values: list[float], seed: int = 7) -> tuple[float, float, float]:
    if not values:
        return (math.nan, math.nan, math.nan)
    mean = statistics.fmean(values)
    if len(values) < 2:
        return (mean, mean, mean)
    rng = random.Random(seed)
    samples = []
    for _ in range(4000):
        samples.append(statistics.fmean(rng.choices(values, k=len(values))))
    samples.sort()
    return (mean, samples[int(0.025 * len(samples))], samples[int(0.975 * len(samples))])


def load_chunks(ns: str) -> dict[str, str]:
    with psycopg.connect("postgresql://yegor@127.0.0.1:5432/ocrrag") as conn:
        return dict(
            conn.execute("select chunk_id, text from rv2_chunks where ns=%s", (ns,)).fetchall()
        )


def row_metrics(
    row: dict, pred: dict, chunks: dict[str, str], answer_row: dict | None
) -> dict[str, float]:
    answer = pred.get("answer") or {}
    text = answer.get("text") or ""
    citations = [c for c in answer.get("citations") or [] if c in chunks]
    cited_text = "\n".join(chunks[c] for c in citations)
    ref = row.get("reference_answer") or ""
    gold_nums = numbers(ref)
    got_nums = numbers(text)
    supported_nums = numbers(cited_text)
    values: dict[str, float] = {}
    if row.get("must_refuse"):
        values["refusal_correct"] = (
            1.0
            if answer.get("refused") is True
            else 0.0
            if answer.get("refused") is not None
            else math.nan
        )
        values["refused"] = 1.0 if answer.get("refused") else 0.0
        values["citations_on_refusal"] = float(len(answer.get("citations") or []))
        return values
    if not ref:
        return values
    values["token_f1"] = f1(text, ref)
    values["exact_norm"] = 1.0 if norm(text) == norm(ref) else 0.0
    values["contains_norm"] = 1.0 if norm(ref) and norm(ref) in norm(text) else 0.0
    if gold_nums:
        values["numeric_exact"] = (
            1.0 if all(gold_nums.count(n) <= got_nums.count(n) for n in set(gold_nums)) else 0.0
        )
        values["numeric_grounded"] = (
            1.0
            if all(gold_nums.count(n) <= supported_nums.count(n) for n in set(gold_nums))
            else 0.0
        )
        extra = [n for n in got_nums if n not in supported_nums and n not in gold_nums]
        values["unsupported_number"] = 1.0 if extra else 0.0
    values["answered"] = 0.0 if answer.get("refused") else 1.0
    values["citation_count"] = float(len(answer.get("citations") or []))
    values["cites_chunk"] = 1.0 if citations else 0.0
    relevant = set(row.get("relevant_chunk_ids") or [])
    cited_ids = [c for c in answer.get("citations") or []]
    if cited_ids:
        values["citation_precision"] = (
            0.0 if row.get("must_refuse") else len(set(cited_ids) & relevant) / len(set(cited_ids))
        )
    if relevant:
        values["citation_recall"] = len(set(cited_ids) & relevant) / len(relevant)
    values["refusal_correct"] = (
        1.0 if answer.get("refused") == bool(row.get("must_refuse")) else 0.0
    )
    if answer_row:
        for name, value in (answer_row.get("values") or {}).items():
            values.setdefault(name, float(value))
    return values


def summarize(rows: list[tuple[dict, dict[str, float]]], key: str) -> list[dict]:
    groups: dict[str, list[dict[str, float]]] = defaultdict(list)
    for row, values in rows:
        groups[key(row)].append(values)
    out = []
    names = sorted({name for _, values in rows for name in values})
    for group, items in sorted(groups.items()):
        record = {"group": group, "n": len(items)}
        for name in names:
            vals = [item[name] for item in items if name in item and not math.isnan(item[name])]
            if not vals:
                continue
            mean, lo, hi = ci(vals)
            record[name] = {"mean": mean, "lo": lo, "hi": hi, "n": len(vals)}
        out.append(record)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--predictions", required=True)
    parser.add_argument("--answer-scores", default="")
    parser.add_argument("--out", required=True)
    parser.add_argument("--namespace", default=DEFAULT_NS)
    parser.add_argument("--label", default="")
    parser.add_argument("--rows-out", default="")
    args = parser.parse_args()

    dataset = [
        json.loads(line)
        for line in Path(args.dataset).read_text(encoding="utf-8").splitlines()
        if line
    ]
    by_id = {row["id"]: row for row in dataset}
    predictions = [
        json.loads(line)
        for line in Path(args.predictions).read_text(encoding="utf-8").splitlines()
        if line
    ]
    answer_rows = {}
    if args.answer_scores:
        answer_rows = {
            row["id"]: row
            for row in (
                json.loads(line)
                for line in Path(args.answer_scores).read_text(encoding="utf-8").splitlines()
                if line
            )
        }
    chunks = load_chunks(args.namespace)
    scored: list[tuple[dict, dict[str, float]]] = []
    for pred in predictions:
        row = by_id[pred["id"]]
        scored.append((row, row_metrics(row, pred, chunks, answer_rows.get(pred["id"]))))

    report = {
        "label": args.label,
        "dataset": str(args.dataset),
        "predictions": str(args.predictions),
        "namespace": args.namespace,
        "questions": len(scored),
        "overall": summarize(scored, lambda row: "all"),
        "by_type": summarize(scored, lambda row: row.get("type") or ""),
        "by_split": summarize(scored, lambda row: row.get("split") or ""),
        "by_category": summarize(scored, lambda row: category(row)),
        "by_category_type": summarize(scored, lambda row: f"{category(row)}/{row.get('type')}"),
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.rows_out:
        Path(args.rows_out).write_text(
            "\n".join(
                json.dumps(
                    {
                        "id": row["id"],
                        "type": row.get("type") or "",
                        "split": row.get("split") or "",
                        "values": values,
                    },
                    ensure_ascii=False,
                )
                for row, values in scored
            )
            + "\n",
            encoding="utf-8",
        )
    print(json.dumps({"out": args.out, "questions": len(scored)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
