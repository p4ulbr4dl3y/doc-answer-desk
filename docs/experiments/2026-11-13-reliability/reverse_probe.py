"""Reverse-entailment probe: does a cited chunk support the answer it is attached to?

Research only. The question-side semantic probe tested `question -> cited chunk`. This
probe tests `answer -> cited chunk` with the same reranker and cache. No production code
imports this module.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from semantic_probe import (
    CACHE,
    MAX_FALSE_REFUSAL,
    ROOT,
    RUNS,
    auc_lower_is_positive,
    fetch_texts,
    load_items,
    score_documents,
    threshold_for,
)

OUT = RUNS / "reverse-probe.json"
ROWS = RUNS / "reverse-probe.rows.jsonl"
PRIMARY = "reverse_min"
FEATURES = (
    "reverse_max",
    "reverse_min",
    "reverse_mean",
    "combined_max",
    "combined_mean",
)


def load_previous() -> dict[tuple[str, str], dict[str, Any]]:
    path = RUNS / "semantic-probe.rows.jsonl"
    return {
        (str(row["group"]), str(row["id"])): row
        for row in map(json.loads, path.open(encoding="utf-8"))
    }


def reverse_values(answer: float | None, cites: list[float]) -> dict[str, float | None]:
    reverse_max = max(cites) if cites else None
    reverse_min = min(cites) if cites else None
    reverse_mean = sum(cites) / len(cites) if cites else None
    answer_value = answer
    return {
        "answer": answer_value,
        "reverse_max": reverse_max,
        "reverse_min": reverse_min,
        "reverse_mean": reverse_mean,
        "combined_max": (
            min(answer_value, reverse_max)
            if answer_value is not None and reverse_max is not None
            else answer_value
        ),
        "combined_mean": (
            min(answer_value, reverse_mean)
            if answer_value is not None and reverse_mean is not None
            else answer_value
        ),
    }


def build_features() -> list[dict[str, Any]]:
    items = load_items()
    previous = load_previous()
    texts = fetch_texts(
        {chunk_id for item in items for chunk_id in item.citations}
    )
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    with sqlite3.connect(CACHE) as cache:
        cache.execute(
            "create table if not exists scores (key text primary key, score real not null)"
        )
        for index, item in enumerate(items, 1):
            if item.refused or not item.answer:
                continue
            cite_texts = [
                texts[chunk_id]
                for chunk_id in dict.fromkeys(item.citations)
                if chunk_id in texts
            ]
            cite_scores = (
                [
                    score
                    for score in score_documents(item.answer, cite_texts, cache)
                    if score is not None
                ]
                if cite_texts
                else []
            )
            prior = previous.get((item.group, item.id), {}).get("values", {})
            question_support = prior.get("support")
            values = reverse_values(question_support, cite_scores)
            row = {
                "group": item.group,
                "id": item.id,
                "must_refuse": item.must_refuse,
                "citations": len(cite_texts),
                "values": values,
            }
            rows.append(row)
            print(
                f"{index}/{len(items)} {item.group} {item.id}"
                f" min={values['reverse_min']} max={values['reverse_max']}",
                flush=True,
            )
    return rows


def values_for(
    rows: list[dict[str, Any]], group: str, predicate: Callable[[dict[str, Any]], bool], feature: str
) -> list[float]:
    return [
        float(row["values"][feature])
        for row in rows
        if row["group"] == group
        and predicate(row)
        and row["values"][feature] is not None
    ]


def operating(
    rows: list[dict[str, Any]], feature: str, threshold: float
) -> dict[str, Any]:
    items = {
        "ood": [row for row in rows if row["group"] == "ood"],
        "dev": [row for row in rows if row["group"] == "dev"],
    }
    ood = items["ood"]
    dev = items["dev"]
    ood_new = sum(
        row["must_refuse"]
        and row["values"][feature] is not None
        and row["values"][feature] <= threshold
        for row in ood
    )
    dev_new = sum(
        row["must_refuse"]
        and row["values"][feature] is not None
        and row["values"][feature] <= threshold
        for row in dev
    )
    dev_false = sum(
        not row["must_refuse"]
        and row["values"][feature] is not None
        and row["values"][feature] <= threshold
        for row in dev
    )
    clean_new = sum(
        not row["must_refuse"]
        and row["values"][feature] is not None
        and row["values"][feature] <= threshold
        for row in rows
        if row["group"] == "clean"
    )
    return {
        "threshold": threshold,
        "ood_answered": len(ood),
        "ood_new_refusals": ood_new,
        "ood_false_answers_left": len(ood) - ood_new,
        "dev_answered": len(dev),
        "dev_new_refusals": dev_new,
        "dev_false_refusals": dev_false,
        "clean_false_refusals": clean_new,
        "clean_total": sum(
            1
            for row in rows
            if row["group"] == "clean" and not row["must_refuse"]
        ),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "counts": {
            "dev_false_answers": len(values_for(rows, "dev", lambda r: r["must_refuse"], PRIMARY)),
            "dev_answerable": len(
                values_for(rows, "dev", lambda r: not r["must_refuse"], PRIMARY)
            ),
            "ood_false_answers": len(
                values_for(rows, "ood", lambda r: r["must_refuse"], PRIMARY)
            ),
            "clean_answerable": len(
                values_for(rows, "clean", lambda r: not r["must_refuse"], PRIMARY)
            ),
        },
        "auc": {},
        "operating": {},
        "primary": PRIMARY,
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
        cut = float(chosen["threshold"])
        result["operating"][feature] = {
            **operating(rows, feature, cut),
            "dev_caught": chosen["caught"],
            "dev_false_refusal_from_threshold": chosen["false_refusal"],
        }
    return result


def main() -> None:
    rows = build_features()
    result = summarize(rows)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with ROWS.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
