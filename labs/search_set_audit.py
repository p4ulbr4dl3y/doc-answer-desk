"""Read a searcher delivery as the world it claims to be drawn from, and say where it lies.

`merge_sets` gates a row on its shape; this reads the finished set for the four things that look
green from the outside and were wrong in `search-v9` on 2026-11-09:

  identity   `tools_sha256`/`search_k` were `null` in the report and "unique" anyway, so a set
             trained against a schema the server never sends passed its own gate;
  evidence   a `stop` row must show the fact it claims to have found, from the chunk it names,
             and a `give-up` row must not show its own document - the two errors the reward calls
             a false stop and a false surrender;
  splits     one document in one split, `_split`` equal to `meta.split`, one target per prompt;
  shape      every row is a trace ending in one `finish_search` call, with the arguments that
             agree with its own variant.

    python labs/search_set_audit.py --dir ~/.cache/ocrrag/sft/dataset/search-v9
    python labs/search_set_audit.py --dir ... --db postgresql://yegor@127.0.0.1:5432/ocrrag

The `--db` half is the only place the live index is read: it answers "does this document exist",
which is what makes a `give-up` true or false where it will actually run.
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import merge_sets as ms

SPLITS = ("train", "val", "test")


def common_prefix(texts: list[str]) -> str:
    """The shared head of every system prompt; the tail is the trace's own state."""
    if not texts:
        return ""
    base = texts[0]
    for text in texts[1:]:
        while not text.startswith(base):
            base = base[:-1]
        if not base:
            break
    return base


def load(directory: pathlib.Path) -> tuple[list[dict], dict[str, list[dict]]]:
    rows: list[dict] = []
    by_split: dict[str, list[dict]] = {}
    for split in SPLITS:
        path = directory / f"{split}.jsonl"
        if not path.is_file():
            continue
        part = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        by_split[split] = part
        rows.extend(part)
    return rows, by_split


def calls(row: dict) -> list[dict]:
    return [
        call.get("function") or {}
        for m in row.get("completion") or []
        for call in m.get("tool_calls") or []
    ]


def asked(row: dict) -> list[str]:
    """Queries the row has already sent - the trace, not the target."""
    out: list[str] = []
    for message in ms.turns(row):
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            if function.get("name") != "search_documents":
                continue
            arguments = function.get("arguments") or {}
            out.extend(str(q) for q in (arguments.get("queries") or []))
    return out


def check_identity(rows: list[dict], report: dict) -> list[str]:
    problems: list[str] = []
    for key in ("tools_sha256", "search_k"):
        values = {json.dumps(ms.identity_value(row, key, "search")) for row in rows}
        if len(values) != 1 or "null" in values:
            problems.append(f"{key}: {sorted(values)[:3]}")
        if report.get("serving", {}).get(key) is None:
            problems.append(f"{key}: не записан в report.serving")
    return problems


def check_shape(rows: list[dict]) -> list[str]:
    problems: list[str] = []
    for row in rows:
        meta = row.get("meta") or {}
        variant = meta.get("variant")
        found = calls(row)
        if len(found) != 1:
            problems.append(f"{meta.get('id')}: {len(found)} вызовов в цели")
            continue
        function = found[0]
        if variant == "search":
            if function.get("name") != "search_documents":
                problems.append(f"{meta.get('id')}: search заканчивается {function.get('name')}")
            continue
        if function.get("name") != "finish_search":
            problems.append(f"{meta.get('id')}: {variant} заканчивается {function.get('name')}")
            continue
        if function.get("arguments", {}).get("found") is not (variant == "stop"):
            problems.append(f"{meta.get('id')}: found не согласован с {variant}")
    return problems


def check_splits(by_split: dict[str, list[dict]]) -> list[str]:
    problems: list[str] = []
    where: dict[str, set[str]] = collections.defaultdict(set)
    seen_id: dict[str, str] = {}
    seen_prompt: dict[str, str] = {}
    for split, rows in by_split.items():
        for row in rows:
            meta = row.get("meta") or {}
            name = ms.row_id(row)
            where[meta.get("document_id") or ""].add(split)
            if name in seen_id:
                problems.append(f"id {name} дважды: {seen_id[name]} и {split}")
            seen_id[name] = split
            if row.get("_split") not in {None, split}:
                problems.append(f"{name}: _split {row['_split']} в {split}")
            if meta.get("split") != split:
                problems.append(f"{name}: meta.split {meta.get('split')} в {split}")
            prompt = json.dumps(row.get("prompt"), ensure_ascii=False, sort_keys=True)
            target = json.dumps(row.get("completion"), ensure_ascii=False, sort_keys=True)
            if prompt in seen_prompt and seen_prompt[prompt] != target:
                problems.append(f"{name}: один промпт, две цели")
            seen_prompt.setdefault(prompt, target)
    for document, splits in where.items():
        if document and len(splits) > 1:
            problems.append(f"документ {document} в {sorted(splits)}")
    return problems


def check_evidence(rows: list[dict], db: dict[str, str] | None) -> list[str]:
    problems: list[str] = []
    dropped = collections.Counter()
    for row in rows:
        meta = row.get("meta") or {}
        name = ms.row_id(row)
        variant = meta.get("variant")
        blocks = ms.rendered_blocks(row)
        reference = str(meta.get("reference") or "")
        if variant == "stop":
            source = str(meta.get("source_chunk_id") or "")
            if source not in blocks:
                problems.append(f"{name}: исходный чанк {source} не на экране")
            elif db is not None and db.get(source) and db[source] != meta.get("document_id"):
                problems.append(f"{name}: чанк {source} принадлежит {db[source]}")
            if not ms.reference_readable(row):
                problems.append(f"{name}: факт не читается в промпте")
            dropped["stop"] += 1
        elif variant == "give-up":
            own = meta.get("document_id")
            if any(document == own for document, _ in blocks.values()):
                problems.append(f"{name}: свой документ на экране")
            if str(meta.get("excluded_document") or "") != str(own):
                problems.append(f"{name}: excluded_document не записан")
            if not meta.get("unanswerable"):
                problems.append(f"{name}: give-up без unanswerable")
            if db is not None and own in set(db.values()):
                dropped["give_up_in_index"] += 1
            dropped["give-up"] += 1
        elif variant == "search":
            history = asked(row)
            if len(set(history)) != len(history):
                problems.append(f"{name}: повторный запрос в трейсе")
            visible = ms.fold("\n".join(str(m.get("content") or "") for m in ms.turns(row)))
            if len(reference.split()) >= 3 and ms.fold(reference) in visible:
                problems.append(f"{name}: ищет, а факт уже на экране")
            dropped["search"] += 1
    if dropped["give_up_in_index"]:
        print(
            f"  примечание: {dropped['give_up_in_index']} give-up строк спрашивают про документ, "
            "который в индексе есть - мир воспроизводится только через exclude_documents"
        )
    return problems


def read_chunk_owners(url: str, namespace: str) -> dict[str, str]:
    """chunk_id -> document id, for the namespace the set names.

    The table carries both: the short `document_id` the questions were built around, and the long
    `attrs.doc_id` naming the source file. Only the first one belongs in a row's meta.
    """
    import psycopg

    with psycopg.connect(url) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select chunk_id, document_id from metal_chunks where ns like %s",
            (f"%{namespace}%",),
        )
        return {str(chunk): str(document) for chunk, document in cursor.fetchall()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="search_set_audit", description=__doc__.splitlines()[0])
    parser.add_argument("--dir", required=True)
    parser.add_argument("--db", default=None, help="postgres url for the live index check")
    args = parser.parse_args(argv)

    directory = pathlib.Path(args.dir).expanduser()
    rows, by_split = load(directory)
    report_path = directory / "report.json"
    report = json.loads(report_path.read_text()) if report_path.is_file() else {}
    db = None
    if args.db:
        identity = report.get("provenance", {}).get("index_hash", {}).get("values", {})
        # `report.provenance` holds JSON-encoded values, namespace ids are its first 8 characters.
        recorded = json.loads(next(iter(identity))) if identity else ""
        db = read_chunk_owners(args.db, str(recorded)[:8])

    families = collections.Counter((row.get("meta") or {}).get("variant") for row in rows)
    buckets = collections.Counter((row.get("meta") or {}).get("bucket") for row in rows)
    systems = {str((row.get("prompt") or [{}])[0].get("content") or "") for row in rows}
    base = common_prefix(sorted(systems))
    gates = {
        "identity": check_identity(rows, report),
        "shape": check_shape(rows),
        "splits": check_splits(by_split),
        "evidence": check_evidence(rows, db),
    }
    if len(base) < 1000:
        # The deep v2 seam appends a recovery block (the first pass's fragments and queries) to the
        # same system prompt, so the text varies by design - what must not vary is the base.
        gates["system"] = [f"общая часть {len(base)} символов, ожидалось не меньше 1000"]
    print(
        json.dumps(
            {
                "rows": len(rows),
                "families": dict(families),
                "buckets": dict(buckets),
                "system_prompts": len(systems),
            },
            ensure_ascii=False,
        )
    )
    bad = 0
    for name, problems in gates.items():
        print(
            f"{'PASS' if not problems else 'FAIL'} {name}"
            + ("" if not problems else f": {len(problems)}")
        )
        for problem in problems[:8]:
            print("   ", problem)
        bad += len(problems)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
