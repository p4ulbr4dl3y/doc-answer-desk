"""Analyze row/segment-level NLI scores against the reliability sets."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from nli_probe import OUT, ROWS, operating, values_for
from semantic_probe import RUNS, auc_lower_is_positive, load_items, threshold_for

SCORES = RUNS / "nli-row-scores.jsonl"
ROW_OUT = RUNS / "nli-row-probe.json"
ROW_VALUES = RUNS / "nli-row-probe.rows.jsonl"
PRIMARY = "nli_max"
MAX_FALSE_REFUSAL = 0.05


def aggregate() -> list[dict]:
    scores: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)
    for row in map(json.loads, SCORES.open(encoding="utf-8")):
        key = (str(row["group"]), str(row["id"]))
        cite = int(row["cite_index"])
        value = float(row["entailment"])
        scores[key][cite] = max(scores[key].get(cite, 0.0), value)
    items = {(item.group, item.id): item for item in load_items()}
    rows: list[dict] = []
    for key, cites in scores.items():
        item = items[key]
        cite_values = list(cites.values())
        rows.append(
            {
                "group": item.group,
                "id": item.id,
                "must_refuse": item.must_refuse,
                "citations": len(cite_values),
                "values": {
                    "nli_max": max(cite_values),
                    "nli_mean": sum(cite_values) / len(cite_values),
                    "nli_min": min(cite_values),
                },
            }
        )
    return rows


def main() -> None:
    rows = aggregate()
    items = load_items()
    result = {
        "primary": PRIMARY,
        "mode": "row/segment level, max over segments per citation, then max over citations",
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
    for feature in ("nli_max", "nli_mean", "nli_min"):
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
    ROW_OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with ROW_VALUES.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
