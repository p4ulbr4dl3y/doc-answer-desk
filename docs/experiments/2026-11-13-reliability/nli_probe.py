"""Build NLI pairs and score the resulting entailment probe offline.

Research only. The remote Colab script reads `runs/nli-pairs.jsonl`, runs a
multilingual NLI model with premise=cited chunk and hypothesis=answer, and writes
`runs/nli-scores.jsonl`. This module builds the pairs and analyzes the scores.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from semantic_probe import (
    ROOT,
    RUNS,
    auc_lower_is_positive,
    fetch_texts,
    load_items,
    threshold_for,
)

PAIRS = RUNS / "nli-pairs.jsonl"
SCORES = RUNS / "nli-scores.jsonl"
OUT = RUNS / "nli-probe.json"
ROWS = RUNS / "nli-probe.rows.jsonl"
PRIMARY = "nli_mean"
FEATURES = ("nli_max", "nli_min", "nli_mean")
MAX_FALSE_REFUSAL = 0.05


def build_pairs() -> None:
    items = load_items()
    texts = fetch_texts({chunk_id for item in items for chunk_id in item.citations})
    total = 0
    with PAIRS.open("w", encoding="utf-8") as handle:
        for item in items:
            if item.refused or not item.answer:
                continue
            for index, chunk_id in enumerate(dict.fromkeys(item.citations)):
                premise = texts.get(chunk_id)
                if not premise:
                    continue
                record = {
                    "key": f"{item.group}:{item.id}",
                    "group": item.group,
                    "id": item.id,
                    "cite_index": index,
                    "premise": premise[:12000],
                    "hypothesis": item.answer[:4000],
                }
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                total += 1
    print(f"pairs={total} out={PAIRS}")


def values_for(
    rows: list[dict[str, Any]],
    group: str,
    predicate: Any,
    feature: str,
) -> list[float]:
    return [
        float(row["values"][feature])
        for row in rows
        if row["group"] == group and predicate(row) and row["values"][feature] is not None
    ]


def load_scores() -> dict[tuple[str, str], list[float]]:
    scores: dict[tuple[str, str], list[float]] = defaultdict(list)
    for row in map(json.loads, SCORES.open(encoding="utf-8")):
        key = (str(row["group"]), str(row["id"]))
        scores[key].append(float(row["entailment"]))
    return scores


def aggregate() -> list[dict[str, Any]]:
    scores = load_scores()
    previous = {
        (str(row["group"]), str(row["id"])): row
        for row in map(
            json.loads,
            (RUNS / "semantic-probe.rows.jsonl").open(encoding="utf-8"),
        )
    }
    rows: list[dict[str, Any]] = []
    for item in load_items():
        values = scores.get((item.group, item.id), [])
        if not values:
            continue
        prior = previous.get((item.group, item.id), {}).get("values", {})
        nli_max = max(values)
        nli_min = min(values)
        nli_mean = sum(values) / len(values)
        rows.append(
            {
                "group": item.group,
                "id": item.id,
                "must_refuse": item.must_refuse,
                "citations": len(values),
                "values": {
                    "nli_max": nli_max,
                    "nli_min": nli_min,
                    "nli_mean": nli_mean,
                    "question_support": prior.get("support"),
                },
            }
        )
    return rows


def operating(
    rows: list[dict[str, Any]],
    items: list[Any],
    feature: str,
    threshold: float,
) -> dict[str, Any]:
    def below(row: dict[str, Any]) -> bool:
        value = row["values"][feature]
        return value is not None and value <= threshold

    group = {
        name: [row for row in rows if row["group"] == name] for name in ("dev", "ood", "clean")
    }
    ood_items = [item for item in items if item.group == "ood"]
    dev_items = [item for item in items if item.group == "dev"]
    clean_items = [item for item in items if item.group == "clean"]
    ood_new = sum(row["must_refuse"] and below(row) for row in group["ood"])
    dev_new = sum(row["must_refuse"] and below(row) for row in group["dev"])
    dev_new_false = sum(not row["must_refuse"] and below(row) for row in group["dev"])
    clean_new_false = sum(not row["must_refuse"] and below(row) for row in group["clean"])
    ood_before = sum(item.must_refuse and item.refused for item in ood_items)
    dev_before = sum(item.must_refuse and item.refused for item in dev_items)
    clean_before = sum(not item.must_refuse and item.refused for item in clean_items)
    total_ood = len(ood_items)
    total_dev_refusal = sum(item.must_refuse for item in dev_items)
    total_dev_answerable = sum(not item.must_refuse for item in dev_items)
    total_clean_answerable = sum(not item.must_refuse for item in clean_items)
    return {
        "threshold": threshold,
        "ood_refused_before": ood_before,
        "ood_new_refusals": ood_new,
        "ood_refusal": (ood_before + ood_new) / total_ood if total_ood else None,
        "ood_total": total_ood,
        "ood_false_left": sum(item.must_refuse and not item.refused for item in ood_items)
        - ood_new,
        "dev_near_miss_before": dev_before,
        "dev_near_miss_new": dev_new,
        "dev_near_miss_refusal": (dev_before + dev_new) / total_dev_refusal,
        "dev_false_refusal_before": sum(
            not item.must_refuse and item.refused for item in dev_items
        ),
        "dev_false_refusal_new": dev_new_false,
        "dev_false_refusal_total": (
            sum(not item.must_refuse and item.refused for item in dev_items) + dev_new_false
        )
        / total_dev_answerable,
        "dev_answerable_total": total_dev_answerable,
        "clean_false_refusal": (clean_before + clean_new_false) / total_clean_answerable,
        "clean_answerable_total": total_clean_answerable,
    }


def summarize() -> dict[str, Any]:
    rows = aggregate()
    items = load_items()
    result: dict[str, Any] = {
        "primary": PRIMARY,
        "counts": {
            "dev_false_answers": len(values_for(rows, "dev", lambda r: r["must_refuse"], PRIMARY)),
            "dev_answerable": len(values_for(rows, "dev", lambda r: not r["must_refuse"], PRIMARY)),
            "ood_false_answers": len(values_for(rows, "ood", lambda r: r["must_refuse"], PRIMARY)),
            "clean_answerable": len(
                values_for(rows, "clean", lambda r: not r["must_refuse"], PRIMARY)
            ),
        },
        "auc": {},
        "operating": {},
    }
    for feature in FEATURES:
        positive = values_for(rows, "dev", lambda r: r["must_refuse"], feature)
        negative = values_for(rows, "dev", lambda r: not r["must_refuse"], feature)
        ood_positive = values_for(rows, "ood", lambda r: r["must_refuse"], feature)
        clean_negative = values_for(rows, "clean", lambda r: not r["must_refuse"], feature)
        result["auc"][feature] = {
            "dev": auc_lower_is_positive(positive, negative),
            "ood_vs_clean": auc_lower_is_positive(ood_positive, clean_negative),
        }
        chosen = threshold_for(positive, negative, MAX_FALSE_REFUSAL)
        result["operating"][feature] = {
            **operating(rows, items, feature, float(chosen["threshold"])),
            "dev_caught": chosen["caught"],
            "dev_false_refusal_from_threshold": chosen["false_refusal"],
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", action="store_true")
    parser.add_argument("--analyze", action="store_true")
    args = parser.parse_args()
    if args.pairs:
        build_pairs()
    elif args.analyze:
        result = summarize()
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        with ROWS.open("w", encoding="utf-8") as handle:
            for row in aggregate():
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        parser.error("choose --pairs or --analyze")


if __name__ == "__main__":
    main()
