"""Move whole documents into validation until it is at least the requested share.

The merge gate forbids a document in two splits, and the answerer's original split gives about
10% validation on this corpus. A cap on train cannot fix that: the required validation count is
a share of the *whole* set, and cutting train only shrinks the denominator. So this step moves a
few entire train documents, deterministically, and leaves test alone.

Rows are moved by document, never by row: a validation row from a document the model trained on
is a memorised answer, not a measurement.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import pathlib
from typing import Any

SPLITS = ("train", "val", "test")


def read(path: pathlib.Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def write(path: pathlib.Path, rows: list[dict[str, Any]]) -> None:
    body = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(body, encoding="utf-8")


def document(row: dict[str, Any]) -> str:
    return str((row.get("meta") or {}).get("document_id") or "")


def document_rank(document_id: str) -> str:
    return hashlib.sha256(document_id.encode()).hexdigest()


def balance(directory: pathlib.Path, share: float) -> dict[str, Any]:
    rows = {split: read(directory / f"{split}.jsonl") for split in SPLITS}
    total = sum(len(items) for items in rows.values())
    target = math.ceil(total * share)
    before = len(rows["val"])
    if before >= target:
        return {
            "rows": total,
            "val": before,
            "target": target,
            "moved_documents": [],
            "note": "already at or above target",
        }

    # Every document's split is one value; a document that appears twice is already a merge bug.
    by_document: dict[str, set[str]] = collections.defaultdict(set)
    for split, items in rows.items():
        for row in items:
            by_document[document(row)].add(split)
    straddling = {doc: sorted(splits) for doc, splits in by_document.items() if len(splits) != 1}
    if straddling:
        raise SystemExit(f"документ уже в двух сплитах: {dict(list(straddling.items())[:3])}")

    # Move whole train documents, in a hash order independent of file order.
    candidates = sorted(
        (doc for doc, splits in by_document.items() if splits == {"train"}),
        key=document_rank,
    )
    moved: list[str] = []
    val = list(rows["val"])
    train = list(rows["train"])
    for doc in candidates:
        if len(val) >= target:
            break
        keep = [row for row in train if document(row) != doc]
        if len(keep) == len(train):
            continue
        val.extend(row for row in train if document(row) == doc)
        train = keep
        moved.append(doc)
    if len(val) < target:
        raise SystemExit(
            f"не хватило train-документов: val {len(val)} < target {target}; "
            "нужен отдельный test->val перенос, но test не трогаем"
        )

    rows["train"], rows["val"] = train, val
    for split in SPLITS:
        for row in rows[split]:
            row.setdefault("meta", {})["split"] = split
        write(directory / f"{split}.jsonl", rows[split])

    mix_path = directory / "mix.jsonl"
    mix = read(mix_path) if mix_path.is_file() else []
    source_of = {str(item.get("id") or ""): str(item.get("source") or "merged") for item in mix}

    report_path = directory / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report.update(
        {
            "rows": total,
            "train": len(train),
            "val": len(val),
            "test": len(rows["test"]),
            "split_balance": {
                "val_share_before": before / total if total else 0.0,
                "val_share_after": len(val) / total if total else 0.0,
                "target": target,
                "moved_documents": moved,
            },
        }
    )
    report["by_source_split"] = {
        f"{source}:{split}": count
        for (source, split), count in collections.Counter(
            (source_of.get(str((row.get("meta") or {}).get("id") or ""), "merged"), split)
            for split in SPLITS
            for row in rows[split]
        ).items()
    }
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if mix:
        new_split = {
            str((row.get("meta") or {}).get("id")): split for split in SPLITS for row in rows[split]
        }
        for item in mix:
            key = str(item.get("id") or "")
            if key in new_split:
                item["split"] = new_split[key]
        write(mix_path, mix)

    return {
        "rows": total,
        "target": target,
        "val_before": before,
        "val_after": len(val),
        "share_after": len(val) / total if total else 0.0,
        "moved_documents": moved,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", required=True)
    parser.add_argument("--val-share", type=float, default=0.15)
    args = parser.parse_args()
    print(
        json.dumps(
            balance(pathlib.Path(args.dir).expanduser(), args.val_share),
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
