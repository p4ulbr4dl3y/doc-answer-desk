"""Check that the recorded windows still exist in the index the traces will be collected on.

The refusal rows carry the chunk ids the primary answerer was shown. The deep pass shows
the same window, so a missing id means the deep turn starts from a different window than
the refusal it is supposed to continue - the trace would teach "refuse again" on fragments
the model never saw.

    .venv/bin/python labs/deep_hits_check.py \\
        --rows ~/.cache/ocrrag/deep-trace/deep-refusals.jsonl \\
        --namespace distill-ocr_uocr2-q4km-ru-20261028_giga_1024_2021b1ed
"""

from __future__ import annotations

import argparse
import collections
import json
import re
from pathlib import Path

import psycopg

DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"
ID_IN_BRACKETS = re.compile(r"\[([0-9a-f]{16})\]")


def example_ids(path: Path | None) -> set[str]:
    """Ids the system prompt shows as a citation example, not as a real chunk.

    The plain system prompt says "cite like the header does: [3f9c1d2e7b6a4c50]".
    The recording that produced the refusal rows scraped the ids out of the whole
    prompt, so that id landed in `shown` of every row and never resolves.
    """
    if path is None:
        return set()
    found: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        for message in row.get("messages") or ():
            if message.get("role") == "system":
                found.update(ID_IN_BRACKETS.findall(str(message.get("content") or "")))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deep_hits_check", description=__doc__.splitlines()[0])
    parser.add_argument("--rows", action="append", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--dsn", default=DSN)
    parser.add_argument(
        "--plain",
        help="the plain SFT set, to learn the example id of the system prompt",
    )
    args = parser.parse_args(argv)

    examples = example_ids(Path(args.plain).expanduser() if args.plain else None)

    rows: list[dict] = []
    for path in (Path(p).expanduser() for p in args.rows):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    wanted: dict[str, list[str]] = {}
    hits_only: dict[str, list[str]] = {}
    for row in rows:
        key = row.get("id") or row.get("query", "")[:40]
        hits = [chunk for chunk in (row.get("hits") or []) if chunk not in examples]
        shown = [chunk for chunk in (row.get("shown") or []) if chunk not in examples]
        wanted[key] = list(dict.fromkeys(hits + shown))
        hits_only[key] = list(dict.fromkeys(hits))
    all_ids = {chunk for ids in wanted.values() for chunk in ids}

    present: set[str] = set()
    with psycopg.connect(args.dsn) as connection:
        cursor = connection.cursor()
        unique = list(all_ids)
        for start in range(0, len(unique), 500):
            cursor.execute(
                "select chunk_id from eval_chunks where ns = %s and chunk_id = any(%s)",
                (args.namespace, unique[start : start + 500]),
            )
            present.update(row[0] for row in cursor.fetchall())

    per_row = {key: sum(1 for chunk in ids if chunk in present) for key, ids in wanted.items()}
    per_hits = {key: sum(1 for chunk in ids if chunk in present) for key, ids in hits_only.items()}
    full = sum(1 for key, count in per_row.items() if count == len(wanted[key]) and count > 0)
    full_hits = sum(
        1 for key, count in per_hits.items() if count == len(hits_only[key]) and count > 0
    )
    empty = sum(1 for count in per_row.values() if count == 0)
    report = {
        "rows": len(rows),
        "distinct_ids": len(all_ids),
        "present": len(present),
        "rows_fully_resolved": full,
        "rows_with_all_hits": full_hits,
        "rows_without_any_hit": empty,
        "example_ids_ignored": sorted(examples),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    worst = collections.Counter(per_row.values())
    print("hits per row:", dict(sorted(worst.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
