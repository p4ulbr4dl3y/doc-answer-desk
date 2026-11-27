"""Are the refusal rows actually unanswerable?

A few thousand training rows teach the adapter one rule: when the window holds no answer, refuse.
That rule is only learnable if the label is true. It is checked here without a model, because the
dataset already carries both halves of the proof:

* `meta.reference` - the sentence the question was written from;
* the prompt       - the eight fragments the model will actually see.

If the reference survives normalisation inside the window, the row is a positive wearing a refusal
label: it teaches the model to deny a fact that is sitting in front of it, and no amount of training
can satisfy it. Numbers are checked separately, because a fact can be restated in other words.

Usage: python labs/sft_refusal_audit.py <data_dir> [out.json]
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def normalise(text: str) -> str:
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[^0-9a-zа-я]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def numbers(text: str) -> set[str]:
    return {m.group(0).replace(",", ".").rstrip(".") for m in NUMBER.finditer(text)}


def audit(path: Path) -> dict[str, object]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    stats: dict[str, dict[str, int]] = {}
    examples: list[dict[str, str]] = []
    for row in rows:
        meta = row["meta"]
        variant = meta.get("variant")
        if variant not in {"refusal", "positive"}:
            continue
        messages = row.get("prompt") or row.get("messages")
        window = "\n".join(m["content"] for m in messages[1:])
        # The delivered plain shape keeps the reference at the top level; reading only `meta` made
        # this audit skip every row of `plain-v9` and report an empty result, which reads as clean.
        reference = str(row.get("reference") or meta.get("reference") or "")
        if not reference.strip():
            continue
        flat_window, flat_reference = normalise(window), normalise(reference)
        # A four-word floor keeps "нет" or "в 2023" from counting as a hit.
        hit = len(flat_reference.split()) >= 4 and flat_reference in flat_window
        shared = numbers(reference) & numbers(window)
        bucket = stats.setdefault(variant, {"rows": 0, "reference_in_window": 0, "numbers_hit": 0})
        bucket["rows"] += 1
        bucket["reference_in_window"] += int(hit)
        bucket["numbers_hit"] += int(bool(shared) and not hit)
        if hit and len(examples) < 6:
            examples.append({"variant": variant, "reference": reference[:160]})
    for variant, bucket in stats.items():
        rows = bucket["rows"] or 1
        print(
            f"{path.name} {variant}: {bucket['rows']} строк, reference дословно в окне "
            f"{bucket['reference_in_window']} ({bucket['reference_in_window'] / rows:.1%}), "
            f"плюс совпали только числа {bucket['numbers_hit']}"
        )
    return {"file": path.name, "stats": stats, "examples": examples}


def main() -> int:
    data_dir = Path(sys.argv[1]).expanduser()
    reports = [audit(data_dir / f"{split}.jsonl") for split in ("train", "val", "test")]
    if len(sys.argv) > 2:
        Path(sys.argv[2]).expanduser().write_text(
            json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    for report in reports:
        for example in report["examples"]:
            print(f"  {report['file']} {example['variant']}: {example['reference']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
