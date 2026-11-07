"""Merge searcher sets into one, and refuse to do it quietly.

Two searcher sets are not a concatenation: they were built on different days from different
sources, and each of the five gates below has already cost a dataset somewhere in this repo.

* **provenance** - `index_hash`, `template_sha256`, `tools_sha256` and `search_k` must be single
  valued *inside* each set and equal *across* sets. A row that teaches a different tool schema is
  not more data, it is a contradiction;
* **shape** - every row's system prompt must start with the plugin's `SEARCHER_SYSTEM_PROMPT`, and
  its target must be one tool call to `search_documents` or `finish_search`. A prompt copied from
  an older render teaches a prompt the server never sends;
* **dedupe** - the same prompt with the same target is one lesson. The same prompt with a
  *different* target is a bug in one of the sets and both copies leave, because no merge can tell
  which of the two labels the environment would have paid;
* **split** - a document must not sit in both `train` and `val`. Splits are inherited per row from
  the set it came from, so a set that recomputed them puts a validation document in the training
  file and the merged stand measures a memorised answer;
* **weight** - files are not equal in size, so a plain `cat` lets the bigger source decide the
  policy. Caps are explicit, seeded, and printed in the report.

Rows are copied byte for byte: what is merged is exactly what was audited. Where each row came
from is a sidecar (`mix.jsonl`), not an edit to `meta`.

    .venv/bin/python labs/merge_searcher_sets.py \
        --set ~/.cache/ocrrag/sft/dataset/deep-search-v1 \
        --set ~/.cache/ocrrag/sft/dataset/search-refusals-v1 \
        --out ~/.cache/ocrrag/sft/dataset/searcher-merged-v1 \
        --source-cap search-refusals-v1=0.5 --variant-cap give-up=200
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import random
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from ocrrag_plugin_answerer_agent.settings import SEARCHER_SYSTEM_PROMPT
from ocrrag_plugin_answerer_agent.tools import FINISH_TOOL_NAME, SEARCH_TOOL_NAME

SPLITS = ("train", "val", "test")
TARGETS = {SEARCH_TOOL_NAME, FINISH_TOOL_NAME}
# The report has had two spellings since the first build: read both, never guess a default.
PROVENANCE = {
    "index_hash": ("index_hashes", "index_hash"),
    "template_sha256": ("templates", "template_sha256"),
    "tools_sha256": ("tools_sha256",),
    "search_k": ("search_k",),
}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def prompt_key(row: dict[str, Any]) -> str:
    """The whole prompt, not the id: ids carry a variant prefix and change between builds."""
    return sha(json.dumps(row.get("prompt"), ensure_ascii=False, sort_keys=True))


def target_key(row: dict[str, Any]) -> str:
    return sha(json.dumps(row.get("completion"), ensure_ascii=False, sort_keys=True))


def single(report: dict[str, Any], field: str, where: str) -> Any:
    for name in PROVENANCE[field]:
        if name in report:
            value = report[name]
            break
    else:
        raise SystemExit(f"{where}: в report.json нет {field}")
    if isinstance(value, list):
        if len(set(map(str, value))) != 1:
            raise SystemExit(f"{where}: {field} не един внутри набора: {value}")
        value = value[0]
    return value


def read_split(directory: pathlib.Path, split: str) -> list[dict[str, Any]]:
    path = directory / f"{split}.jsonl"
    if not path.is_file():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def load(name: str, directory: pathlib.Path) -> dict[str, Any]:
    report_path = directory / "report.json"
    if not report_path.is_file():
        raise SystemExit(f"{name}: нет report.json — провенанс неизвестен, слияние запрещено")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    provenance = {field: single(report, field, name) for field in PROVENANCE}
    rows = {split: read_split(directory, split) for split in SPLITS}
    return {
        "name": name,
        "dir": directory,
        "report": report,
        "provenance": provenance,
        "rows": rows,
    }


def compatible(sets: list[dict[str, Any]]) -> dict[str, Any]:
    """Equal provenance across sets, or no merge: this is the gate that cannot be repaired later."""
    first = sets[0]
    for other in sets[1:]:
        for field in PROVENANCE:
            mine, theirs = first["provenance"][field], other["provenance"][field]
            if mine != theirs:
                raise SystemExit(
                    f"{field}: {first['name']}={mine!r} != {other['name']}={theirs!r} — "
                    "это не слияние, а пересборка на общем индексе"
                )
    return dict(first["provenance"])


def shape_problem(row: dict[str, Any]) -> str | None:
    prompt = row.get("prompt") or []
    head = str((prompt[0] or {}).get("content") or "") if prompt else ""
    if (prompt[0] or {}).get("role") != "system" or not head.startswith(SEARCHER_SYSTEM_PROMPT):
        return "not_searcher_prompt"
    completion = row.get("completion") or []
    calls = [call for message in completion for call in (message.get("tool_calls") or [])]
    if len(calls) != 1:
        return "not_a_decision"
    if (calls[0].get("function") or {}).get("name") not in TARGETS:
        return "not_a_searcher_tool"
    return None


def dedupe(rows: list[dict[str, Any]], dropped: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One prompt, one target: keep it. One prompt, two targets: keep neither."""
    seen: dict[str, dict[str, Any]] = {}
    conflicted: set[str] = set()
    for row in rows:
        key = prompt_key(row)
        first = seen.get(key)
        if first is None:
            seen[key] = row
            continue
        if target_key(first) != target_key(row):
            if key not in conflicted:  # both sides leave, and both are counted once
                dropped.append(
                    {"id": first.get("id"), "why": "label_conflict", "source": first["_source"]}
                )
            conflicted.add(key)
            dropped.append({"id": row.get("id"), "why": "label_conflict", "source": row["_source"]})
        else:
            dropped.append({"id": row.get("id"), "why": "duplicate", "source": row["_source"]})
    return [row for key, row in seen.items() if key not in conflicted]


def straddling(rows: list[dict[str, Any]]) -> dict[str, set[str]]:
    """A document in two splits: the model trains on what the stand validates against."""
    where: dict[str, set[str]] = collections.defaultdict(set)
    for row in rows:
        document = str((row.get("meta") or {}).get("document_id") or "")
        where[document].add(str((row.get("meta") or {}).get("split") or ""))
    return {document: splits for document, splits in where.items() if len(splits) > 1}


def capped(
    rows: list[dict[str, Any]],
    *,
    source_cap: dict[str, float],
    variant_cap: dict[str, int],
    seed: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Seeded thinning, applied to train only: a validation set is not a budget."""
    rng = random.Random(seed)
    report: dict[str, Any] = {"source": {}, "variant": {}}
    for name, share in source_cap.items():
        mine = [row for row in rows if row["_source"] == name]
        order = sorted(mine, key=lambda row: str(row.get("id")))
        rng.shuffle(order)
        keep = round(len(order) * share)
        chosen = {id(row) for row in order[:keep]}
        rows = [row for row in rows if row["_source"] != name or id(row) in chosen]
        report["source"][name] = {"had": len(mine), "kept": keep, "share": share}
    for variant, limit in variant_cap.items():
        mine = [row for row in rows if (row.get("meta") or {}).get("variant") == variant]
        if len(mine) <= limit:
            report["variant"][variant] = {"had": len(mine), "kept": len(mine), "cap": limit}
            continue
        order = sorted(mine, key=lambda row: str(row.get("id")))
        rng.shuffle(order)
        excess = {id(row) for row in order[limit:]}
        rows = [row for row in rows if id(row) not in excess]
        report["variant"][variant] = {"had": len(mine), "kept": limit, "cap": limit}
    return rows, report


def variant_of(row: dict[str, Any]) -> str:
    return str((row.get("meta") or {}).get("variant") or "?")


def clean(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key != "_source"}


def write_jsonl(path: pathlib.Path, rows: list[dict[str, Any]]) -> None:
    body = "".join(json.dumps(clean(row), ensure_ascii=False) + "\n" for row in rows)
    path.write_text(body, encoding="utf-8")


def merge(
    directories: list[pathlib.Path],
    out: pathlib.Path,
    *,
    source_cap: dict[str, float],
    variant_cap: dict[str, int],
    seed: int,
) -> dict[str, Any]:
    sets = [load(directory.name, directory) for directory in directories]
    provenance = compatible(sets)

    dropped: list[dict[str, Any]] = []
    by_split: dict[str, list[dict[str, Any]]] = {split: [] for split in SPLITS}
    for entry in sets:
        for split in SPLITS:
            for row in entry["rows"][split]:
                row = {**row, "_source": entry["name"], "_split": split}
                reason = shape_problem(row)
                if reason is not None:
                    dropped.append({"id": row.get("id"), "why": reason, "source": entry["name"]})
                    continue
                by_split[split].append(row)

    for split in SPLITS:
        by_split[split] = dedupe(by_split[split], dropped)
        # The set's own split wins: rows were split by document before they arrived here, and a
        # second opinion from a hash would move exactly the documents the stand was built on.
        for row in by_split[split]:
            meta = row.get("meta") or {}
            if meta.get("split") != split:
                dropped.append(
                    {
                        "id": row.get("id"),
                        "why": "file_contradicts_meta_split",
                        "source": row["_source"],
                    }
                )
        by_split[split] = [
            row for row in by_split[split] if row.get("meta", {}).get("split") == split
        ]

    problems = straddling([row for split in SPLITS for row in by_split[split]])
    if problems:
        sample = dict(list(problems.items())[:3])
        raise SystemExit(f"документ в двух сплитах: {sample} — слияние запрещено")

    by_split["train"], caps = capped(
        by_split["train"], source_cap=source_cap, variant_cap=variant_cap, seed=seed
    )

    out.mkdir(parents=True, exist_ok=True)
    for split in SPLITS:
        write_jsonl(out / f"{split}.jsonl", by_split[split])
        if split != "train" and not by_split[split]:
            (out / f"{split}.jsonl").unlink()
    write_jsonl(
        out / "mix.jsonl",
        [
            {
                "id": row.get("id") or ((row.get("meta") or {}).get("id")),
                "source": row["_source"],
                "split": split,
                "variant": variant_of(row),
            }
            for split in SPLITS
            for row in by_split[split]
        ],
    )
    write_jsonl(out / "dropped.jsonl", dropped)

    every = [row for split in SPLITS for row in by_split[split]]
    report = {
        "sources": [
            {
                "name": entry["name"],
                "rows": sum(len(rows) for rows in entry["rows"].values()),
                "variants": dict(
                    collections.Counter(
                        variant_of(row) for rows in entry["rows"].values() for row in rows
                    )
                ),
            }
            for entry in sets
        ],
        "rows": len(every),
        "train": len(by_split["train"]),
        "val": len(by_split["val"]),
        "test": len(by_split["test"]),
        "variants": dict(collections.Counter(variant_of(row) for row in every)),
        "by_source_split": {
            f"{source}:{split}": count
            for (source, split), count in collections.Counter(
                (row["_source"], split) for split in SPLITS for row in by_split[split]
            ).items()
        },
        "dropped": dict(collections.Counter(entry["why"] for entry in dropped)),
        "caps": caps,
        "seed": seed,
        "provenance": provenance,
    }
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def parse_pairs(values: list[str], kind: type) -> dict[str, Any]:
    pairs: dict[str, Any] = {}
    for value in values:
        name, _, raw = value.partition("=")
        if not name or not raw:
            raise SystemExit(f"ожидалось ИМЯ=ЗНАЧЕНИЕ, получено {value!r}")
        pairs[name] = kind(raw)
    return pairs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="merge_searcher_sets", description=(__doc__ or "").splitlines()[0]
    )
    parser.add_argument(
        "--set", action="append", required=True, help="каталог набора (report.json + jsonl)"
    )
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--source-cap", action="append", default=[], metavar="ИМЯ=ДОЛЯ")
    parser.add_argument("--variant-cap", action="append", default=[], metavar="ВАРИАНТ=ЧИСЛО")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    merge(
        [pathlib.Path(value).expanduser() for value in args.set],
        args.out.expanduser(),
        source_cap=parse_pairs(args.source_cap, float),
        variant_cap=parse_pairs(args.variant_cap, int),
        seed=args.seed,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
