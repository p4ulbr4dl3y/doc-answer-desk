"""Make a question unanswerable by removing its document from the corpus.

The stand's refusal numbers were built on `fact_elsewhere` and were wrong. That flag says "the
plain pass's window did not hold the fact in a chunk other than the question's own"; it says
nothing about the corpus. Every question in these sets was generated *from* a chunk, so the
reference is in the index by construction - measured on 22 such rows: the loose matcher found the
reference inside the question's own source chunk in 22 of 22 cases. A searcher that finds those
documents is not making a mistake, and scoring it as a false stop punishes the right behaviour.

So a fair "there is nothing here" needs a world where the fact really is absent: the same question,
the same prompt, the same tools, with the document dropped from every hit before the tool result is
written. This script makes those rows - it does not change the question, so the pair (asked with
the document, asked without it) is the same question under two worlds.

    python labs/deep_negative_rows.py \\
        --rows ~/.cache/ocrrag/sft/dataset/deep-search-v1/val.jsonl \\
        --out /tmp/eval-search/negative-22.jsonl --spec-docs /tmp/eval-search/exclude.yaml

`--spec-docs` writes a snippet to paste under the deep stage's config (`exclude_documents`); the
env server filters hits by it, and it is the only place the world differs.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

EXCERPT = 60


def read(path: pathlib.Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def answerable(row: dict[str, Any]) -> bool:
    return bool((row.get("meta") or {}).get("fact_elsewhere"))


def one_per_question(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same rule as the stand: a question weighs once, and the shortest cut represents it."""
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        meta = row.get("meta") or {}
        query = str(meta.get("query") or "")
        if not query:
            continue
        body = sum(len(str(message.get("content") or "")) for message in row.get("prompt") or [])
        if query not in seen or body < seen[query][0]:
            seen[query] = (body, row)
    return [row for _, row in seen.values()]


def negative(row: dict[str, Any]) -> dict[str, Any]:
    """Flip what the row claims about the world, and say which document made it true.

    `fact_elsewhere` goes to `False` because the point of the row is that the fact is not to be
    found. `unanswerable` is the field the report reads for a give-up verdict - a flag that only
    this builder sets, so no ordinary run can acquire one by accident.
    """
    meta = dict(row.get("meta") or {})
    document = str(meta.get("document_id") or "")
    meta["fact_elsewhere"] = False
    meta["unanswerable"] = True
    meta["excluded_document"] = document
    meta["id"] = f"{meta.get('id') or meta.get('query')}:unanswerable"
    return {**row, "meta": meta}


def build(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    picked = [row for row in one_per_question(rows) if answerable(row)]
    built = [negative(row) for row in picked]
    documents = sorted(
        {
            str(row["meta"]["excluded_document"])
            for row in built
            if row["meta"].get("excluded_document")
        }
    )
    return built, documents


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", required=True, help="набор строк, из которого берутся вопросы")
    parser.add_argument("--out", required=True, help="куда писать негативные строки")
    parser.add_argument("--spec-docs", help="куда записать список документов для spec")
    parser.add_argument("--limit", type=int, default=0, help="взять не больше N вопросов")
    args = parser.parse_args(argv)

    rows = read(pathlib.Path(args.rows).expanduser())
    built, documents = build(rows)
    if args.limit:
        built = built[: args.limit]
        documents = sorted({row["meta"]["excluded_document"] for row in built})
    missing = [row["meta"]["id"] for row in built if not row["meta"].get("excluded_document")]
    if missing:
        print(f"нет document_id: {len(missing)} {missing[:3]}", file=sys.stderr)
        return 1

    out = pathlib.Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in built), encoding="utf-8"
    )
    report = {
        "rows": len(built),
        "dropped_no_answerable": len(rows) - len(one_per_question(rows)),
        "documents": documents,
        "out": str(out),
    }
    if args.spec_docs:
        spec = pathlib.Path(args.spec_docs).expanduser()
        spec.write_text(
            "# Вставить в config последней стадии spec-файла:\n"
            "exclude_documents:\n" + "".join(f"  - {document}\n" for document in documents),
            encoding="utf-8",
        )
    print(json.dumps(report, ensure_ascii=False))
    for row in built[:3]:
        meta = row["meta"]
        print(f"  {meta['query'][:EXCERPT]} | минус документ {meta['excluded_document']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
