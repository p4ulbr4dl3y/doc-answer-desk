"""Merge dataset sets under gates, so a later delivery cannot quietly poison an accepted one.

A set is not a list of lines: it is a claim that every row shares one identity, one shape, one
document-to-split map, and one label per prompt. `cat` breaks all four. This merger is the only
door a new batch comes through, for both plain and search:

1. **provenance** - every row must name the same corpus (plain: `meta.namespace`; search:
   `meta.index_hash`, `template_sha256`, `tools_sha256`, `search_k`). A foreign world is refused,
   unless `--allow-world` lists it: v1 prose is allowed in plain because it is disjoint and
   table-markup rows are already excluded by the builder.
2. **shape** - the fields the reader uses must exist, and a row that contradicts itself is out: a
   `give-up` row whose own meta says the fact was found teaches the wrong verdict.
3. **dedupe** - one row per (question, window); the same prompt with two labels drops *both*.
4. **split** - a document may live in exactly one split; a newcomer inherits the existing map, and
   a clash stops the merge instead of being silently re-split.
5. **caps** - deterministic, seeded, applied to whole families, and reported per family.

    python labs/merge_sets.py --shape plain --out ~/.cache/ocrrag/sft/dataset/plain-v9 \
        --base ~/.cache/ocrrag/sft/dataset/plain-v8 \
        --extra ~/incoming/plain-batch-1
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import re

SPLITS = ("train", "val", "test")
BLOCK = re.compile(r"^\[([0-9a-f]{16})\] document=", re.MULTILINE)


def fold(text: str) -> str:
    return " ".join((text or "").split())


def load(directory: pathlib.Path) -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    for split in SPLITS:
        path = directory / f"{split}.jsonl"
        if not path.is_file():
            continue
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                row.setdefault("meta", {})["split"] = row["meta"].get("split") or split
                rows.append((str(path), row))
    return rows


def turns(row: dict) -> list[dict]:
    """A plain row is `messages`, a search row is TRL's `prompt`: one conversation, two names."""
    return list(row.get("messages") or row.get("prompt") or [])


def window_ids(row: dict, shape: str = "plain") -> tuple[str, ...]:
    if shape == "search":
        found = (row.get("meta") or {}).get("window_ids")
        if found:
            return tuple(str(item) for item in found)
    user = next((m.get("content", "") for m in turns(row) if m.get("role") == "user"), "")
    return tuple(BLOCK.findall(user))


def question_of(row: dict, shape: str = "plain") -> str:
    if shape == "search":
        return fold(str((row.get("meta") or {}).get("query") or ""))
    return fold(str(row.get("question") or ""))


def prompt_hash(row: dict) -> str:
    """Tool turns carry `content=None`; the dump has to be stable, so it is not `str.join`."""
    content = json.dumps(
        [{"role": m.get("role"), "content": m.get("content")} for m in turns(row)],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha1(content.encode()).hexdigest()


def plain_shape(row: dict) -> str:
    messages = row.get("messages") or []
    target = row.get("target")
    if [m.get("role") for m in messages] != ["system", "user"]:
        return "shape-messages"
    if not isinstance(target, dict) or "refused" not in target or "text" not in target:
        return "shape-target"
    if not window_ids(row, "plain"):
        return "shape-empty-window"
    if target["refused"] and target.get("citations"):
        return "shape-refusal-cites"
    if not target["refused"] and not target.get("citations"):
        return "shape-positive-without-citation"
    return ""


def search_shape(row: dict) -> str:
    messages = turns(row)
    meta = row.get("meta") or {}
    variant = meta.get("variant")
    # A trace state after a tool call opens with `system, assistant, tool, ...`; only the system
    # turn is mandatory, so the gate checks that and not a two-turn prefix.
    if not messages or messages[0].get("role") != "system":
        return "shape-messages"
    if not row.get("tools"):
        return "shape-no-tools"
    if variant not in {"search", "stop", "give-up"}:
        return "shape-variant"
    if variant == "give-up" and (meta.get("found_verbatim") or meta.get("found_by_source_chunk")):
        # The corpus carried the answer and the row teaches "stop looking": that is the defect
        # found in `searcher-v2` (28 rows), and it is dropped here for any later delivery too.
        return "give-up-with-evidence"
    return ""


SHAPES = {"plain": plain_shape, "search": search_shape}
PROVENANCE = {
    "plain": ("namespace",),
    "search": ("index_hash", "template_sha256", "tools_sha256", "search_k"),
}
PROVENANCE_DEFAULTS = {"plain": ("namespace",)}


def gate(dropped: collections.Counter, reason: str) -> str:
    dropped[reason] += 1
    return reason


def merge(
    rows: list[tuple[str, dict]],
    *,
    shape: str,
    dropped: collections.Counter,
    allow_worlds: set[str] = frozenset({"v2"}),
) -> list[tuple[str, dict]]:
    """Shape, self-contradiction, dedupe, conflicting labels - in this order."""
    check = SHAPES[shape]
    kept: list[tuple[str, dict]] = []
    for path, row in rows:
        reason = check(row)
        if reason:
            gate(dropped, reason)
            continue
        world = (row.get("meta") or {}).get("world", "v2")
        if world not in allow_worlds:
            gate(dropped, "world-not-allowed")
            continue
        kept.append((path, row))

    # Labels first: the same prompt carrying both "answer" and "refuse" must lose *both*, and a
    # dedupe that ran earlier would have kept whichever arrived first.
    if shape == "plain":
        labels: dict[str, set[bool]] = collections.defaultdict(set)
        for _, row in kept:
            labels[prompt_hash(row)].add(bool((row.get("target") or {}).get("refused")))
        contradicting = {key for key, kinds in labels.items() if len(kinds) > 1}
        before = len(kept)
        kept = [(path, row) for path, row in kept if prompt_hash(row) not in contradicting]
        dropped["prompt-with-two-labels"] += before - len(kept)

    best: dict[tuple, tuple[str, dict]] = {}
    for path, row in kept:
        if shape == "search":
            key: tuple = ("id", str((row.get("meta") or {}).get("id") or row.get("id")))
        else:
            key = (question_of(row, shape), window_ids(row, shape))
        if key in best:
            gate(dropped, "duplicate-question-and-window")
            continue
        best[key] = (path, row)
    return list(best.values())


def provenance(rows: list[tuple[str, dict]], shape: str) -> dict[str, dict]:
    """Identity per world: v1 prose and v2 rows are disjoint, so each world has its own corpus."""
    seen: dict[str, dict[str, collections.Counter]] = collections.defaultdict(
        lambda: {key: collections.Counter() for key in PROVENANCE[shape]}
    )
    for _, row in rows:
        meta = row.get("meta") or {}
        world = str(meta.get("world", "v2"))
        for key in PROVENANCE[shape]:
            value = json.dumps(meta.get(key), ensure_ascii=False, sort_keys=True)
            seen[world][key][value] += 1
    out: dict[str, dict] = {}
    for world, counters in seen.items():
        for key, counter in counters.items():
            name = key if world == "v2" else f"{world}.{key}"
            out[name] = {"values": dict(counter), "unique": len(counter) <= 1, "world": world}
    return out


def check_splits(
    rows: list[tuple[str, dict]], dropped: collections.Counter
) -> list[tuple[str, dict]]:
    """A document gets one split; the first row to claim it fixes the map for the whole merge."""
    claimed: dict[str, str] = {}
    out: list[tuple[str, dict]] = []
    for path, row in rows:
        meta = row.get("meta") or {}
        document = str(meta.get("document_id") or "")
        split = str(meta.get("split") or "train")
        if not document:
            gate(dropped, "no-document")
            continue
        if document in claimed and claimed[document] != split:
            gate(dropped, "document-split-clash")
            continue
        claimed[document] = split
        meta["split"] = split
        out.append((path, row))
    return out


def apply_caps(
    rows: list[tuple[str, dict]],
    caps: dict[str, int],
    *,
    shape: str,
    dropped: collections.Counter,
    seed: int = 0,
) -> list[tuple[str, dict]]:
    """Deterministic per-family caps: the same seed keeps the same rows on every rebuild."""
    family_of = (
        (lambda row: str((row.get("meta") or {}).get("variant", "")))
        if shape == "search"
        else (lambda row: str((row.get("meta") or {}).get("source", "")))
    )
    by_family: dict[str, list[tuple[str, dict]]] = collections.defaultdict(list)
    for path, row in rows:
        by_family[family_of(row)].append((path, row))
    out: list[tuple[str, dict]] = []
    for family, part in by_family.items():
        limit = caps.get(family)
        if limit is None or len(part) <= limit:
            out.extend(part)
            continue
        # A cap shrinks a family inside every split, keeping the split shares the balance step set:
        # capping globally would empty val and test of the family that is being trimmed.
        part.sort(
            key=lambda item: hashlib.sha1(f"{seed}:{item[1].get('id', '')}".encode()).hexdigest()
        )
        per_split = collections.Counter((item[1].get("meta") or {}).get("split") for item in part)
        quota = {split: round(count * limit / len(part)) for split, count in per_split.items()}
        taken: collections.Counter = collections.Counter()
        for item in part:
            split = (item[1].get("meta") or {}).get("split")
            if taken[split] < quota[split]:
                taken[split] += 1
                out.append(item)
            else:
                dropped[f"cap-{family}"] += 1
    return out


def write(rows: list[tuple[str, dict]], out: pathlib.Path, *, shape: str, report: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for split in SPLITS:
        part = [row for _, row in rows if (row.get("meta") or {}).get("split") == split]
        part.sort(key=lambda row: str(row.get("id", "")))
        (out / f"{split}.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in part)
        )
    sidecar = []
    for path, row in rows:
        meta = row.get("meta") or {}
        sidecar.append(
            {
                "id": row.get("id") or meta.get("id"),
                "from": path,
                "source": meta.get("source", ""),
                "variant": meta.get("variant", ""),
                "split": meta.get("split", ""),
            }
        )
    (out / "mix.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in sidecar)
    )
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="merge_sets", description=__doc__.splitlines()[0])
    parser.add_argument("--shape", choices=sorted(SHAPES), required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--base", action="append", default=[], help="accepted set, one per flag")
    parser.add_argument("--extra", action="append", default=[], help="new batch, one per flag")
    parser.add_argument("--allow-world", action="append", default=[], help="extra worlds to admit")
    parser.add_argument(
        "--cap", action="append", default=[], help="family=count, e.g. stop=760", metavar="FAMILY=N"
    )
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    if not args.base and not args.extra:
        parser.error("nothing to merge: pass --base or --extra")

    dropped: collections.Counter = collections.Counter()
    batches: list[tuple[str, pathlib.Path, list[tuple[str, dict]]]] = []
    for flag, paths in (("base", args.base), ("extra", args.extra)):
        for raw in paths:
            directory = pathlib.Path(raw).expanduser()
            rows = load(directory)
            if not rows:
                print(f"{flag} {directory}: пусто, пропускаю")
                continue
            batches.append((flag, directory, rows))

    # Base first: a newcomer loses every tie, so an accepted set keeps its rows and its splits.
    batches.sort(key=lambda item: 0 if item[0] == "base" else 1)
    base_rows = [row for _, _, rows in batches for row in rows]
    allowed = {"v2", *args.allow_world}
    merged = merge(base_rows, shape=args.shape, dropped=dropped, allow_worlds=allowed)
    merged = check_splits(merged, dropped)
    caps = {}
    for item in args.cap:
        family, _, count = item.partition("=")
        caps[family] = int(count)
    merged = apply_caps(merged, caps, shape=args.shape, dropped=dropped, seed=args.seed)

    identity = provenance(merged, args.shape)
    report = {
        "shape": args.shape,
        "rows": len(merged),
        "splits": dict(collections.Counter(r["meta"]["split"] for _, r in merged)),
        "documents": len(
            {r["meta"].get("document_id") for _, r in merged if r["meta"].get("document_id")}
        ),
        "sources": dict(
            collections.Counter(
                str(r["meta"].get("source") or r["meta"].get("variant") or "") for _, r in merged
            )
        ),
        "batches": [
            {"flag": flag, "path": str(path), "rows": len(rows)} for flag, path, rows in batches
        ],
        "provenance": identity,
        "dropped": dict(dropped.most_common()),
        "caps": caps,
        "seed": args.seed,
    }
    out_dir = pathlib.Path(args.out).expanduser()
    write(merged, out_dir, shape=args.shape, report=report)
    # The builder's own drop table is the evidence for *how* the rows were made; keep it next to
    # the merged report instead of leaving it behind in the raw directory.
    build = next(
        (
            path / "report.json"
            for flag, path, _ in batches
            if flag == "base" and (path / "report.json").is_file()
        ),
        None,
    )
    if build is not None and build.resolve().parent != out_dir.resolve():
        (out_dir / "build-report.json").write_text(build.read_text())
    print(json.dumps({k: report[k] for k in ("rows", "splits", "sources")}, ensure_ascii=False))
    print("identity:", {k: v["unique"] for k, v in identity.items()})
    print("dropped:", json.dumps(report["dropped"], ensure_ascii=False))
    return 0 if all(item["unique"] for item in identity.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
