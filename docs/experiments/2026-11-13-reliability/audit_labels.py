"""Audit table references and attach the chunks an answer may cite.

Two defects made the reliability numbers untrustworthy:

* a table `reference_answer` can carry the row number (`1.1`) instead of the value
  (`17,64`) that the evidence quote holds. A model answering 17,64 was scored wrong;
* the dataset has no `relevant_chunk_ids`, so `citation_precision` was always 0.

The audit is conservative: it only replaces a reference the evidence itself names as a
row label, and it marks every changed row. A row it cannot place is reported, not guessed.
"""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path

import psycopg

CELL_RE = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")
NUM_RE = re.compile(r"\d[\d\s.,]*\d?")
DEFAULT_NS = "ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_2b02488c"


def text_of(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", raw))).strip()


def normalize(raw: str) -> str:
    return text_of(raw).strip().strip(".").strip()


def cells(quote: str) -> list[str]:
    return [normalize(cell) for cell in CELL_RE.findall(quote or "")]


def has_number(raw: str) -> bool:
    return NUM_RE.search(raw or "") is not None


def audited_reference(row: dict) -> tuple[str, str]:
    """Return `(reference, reason)`; reason is empty when the row is unchanged."""
    ref = normalize(row.get("reference_answer") or "")
    evidence = row.get("evidence") or []
    if not ref or row.get("type") != "table" or not evidence:
        return ref, ""
    quote = evidence[0].get("quote") or ""
    row_cells = cells(quote)
    if len(row_cells) < 2:
        return ref, ""
    first, last = row_cells[0], row_cells[-1]
    # The reference is the row label when it equals (or prefixes) the first cell and does
    # not appear anywhere else in the row. The last cell is the value this row reports.
    label_like = re.fullmatch(r"\d+(?:\.\d+)+", ref) is not None
    label_match = first == ref or first.startswith(ref + ".")
    ref_only_in_first = label_match and ref not in row_cells[1:]
    if label_like and ref_only_in_first and has_number(last) and last != ref:
        return last, "reference_was_row_label"
    return ref, ""


def chunk_ids_for(conn: psycopg.Connection, ns: str, document_id: str, page: int) -> list[str]:
    rows = conn.execute(
        "select chunk_id from rv2_chunks where ns=%s and document_id=%s "
        "and page_from<=%s and page_to>=%s order by order_idx, chunk_id",
        (ns, document_id, page, page),
    ).fetchall()
    return [str(row[0]) for row in rows]


def document_map(conn: psycopg.Connection, ns: str) -> dict[str, str]:
    rows = conn.execute(
        "select document_id, source from rv2_chunks_documents where ns=%s", (ns,)
    ).fetchall()
    return {str(source).removesuffix(".jsonl"): str(document_id) for document_id, source in rows}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--namespace", default=DEFAULT_NS)
    parser.add_argument("--dsn", default="postgresql://yegor@127.0.0.1:5432/ocrrag")
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in Path(args.dataset).read_text(encoding="utf-8").splitlines()
        if line
    ]
    with psycopg.connect(args.dsn) as conn:
        documents = document_map(conn, args.namespace)
        changed: list[dict] = []
        missing: list[dict] = []
        for row in rows:
            old = normalize(row.get("reference_answer") or "")
            new, reason = audited_reference(row)
            row["reference_answer"] = new
            if new != old:
                changed.append({"id": row["id"], "old": old, "new": new, "reason": reason})
            evidence = row.get("evidence") or []
            relevant: set[str] = set()
            found = True
            for item in evidence:
                slug = item.get("document_id") or ""
                resolved = documents.get(slug)
                page = int(item.get("page") or 0)
                if resolved is None or page <= 0:
                    found = False
                    continue
                relevant.update(chunk_ids_for(conn, args.namespace, resolved, page))
            if evidence and found and relevant:
                row["relevant_chunk_ids"] = sorted(relevant)
            elif evidence:
                missing.append({"id": row["id"], "document_id": evidence[0].get("document_id")})

    Path(args.out).write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )
    report = {
        "questions": len(rows),
        "changed_references": changed,
        "missing_relevant": missing,
        "counts": {
            "changed": len(changed),
            "with_relevant_chunk_ids": sum(1 for row in rows if row.get("relevant_chunk_ids")),
            "missing_relevant": len(missing),
        },
        "rule": (
            "table reference equal to the first cell (row label) and absent from the rest "
            "of the quote -> use the last cell when it contains a number"
        ),
    }
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out": args.out, **report["counts"]}))  # noqa: T201


if __name__ == "__main__":
    main()
