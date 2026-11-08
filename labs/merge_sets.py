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
5. **caps** - deterministic, seeded, applied to whole families, and reported per family. The
   seed picks rows by `meta.id`; the top-level `id` exists only in test fixtures, and reading it
   silently turned the cap into "the first N rows of the file" (see `2026-11-10-search-v9-rebuild`).
6. **evidence** - a `stop` row must show the fact it claims to hold, a `give-up` row must not show
   its own document, and a `search` row must not already hold the reference. Each is one gate
   below, and each was found by auditing a set the report called green.

Identity (`tools_sha256`, `search_k`) is read from the row itself - the tool schema it carries -
because a report that says `null` and calls it "unique" proves nothing.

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


BLOCK_HEADER = re.compile(r"\[([0-9a-f]{16})\] document=(\S+) pages=\S+\n")
THOUSANDS = re.compile(r"(?<=\d)[\s\u00a0](?=\d{3})")
NUMBERS = re.compile(r"\d+[.,]?\d*")
WORDS = re.compile(r"[a-z\u0430-\u044f\u0451]{4,}")


def row_id(row: dict) -> str:
    """A row's name is `meta.id`; the top-level `id` is a test fixture, not the shipped shape."""
    meta = row.get("meta") or {}
    return str(meta.get("id") or row.get("id") or "")


def tools_hash(row: dict) -> str:
    tools = row.get("tools") or []
    return hashlib.sha256(
        json.dumps(tools, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def tool_search_k(row: dict) -> int | None:
    """The `k` budget is written in the tool schema, so it is read there and not from a report."""
    for tool in row.get("tools") or []:
        function = tool.get("function") or {}
        if function.get("name") != "search_documents":
            continue
        properties = (function.get("parameters") or {}).get("properties") or {}
        maximum = (properties.get("k") or {}).get("maximum")
        if isinstance(maximum, int):
            return maximum
    return None


def rendered_blocks(row: dict) -> dict[str, tuple[str, str]]:
    """Every fragment the model actually sees, keyed by chunk id, with its document id."""
    blocks: dict[str, tuple[str, str]] = {}
    for message in turns(row):
        content = message.get("content") or ""
        hits = list(BLOCK_HEADER.finditer(content))
        for index, hit in enumerate(hits):
            end = hits[index + 1].start() if index + 1 < len(hits) else len(content)
            blocks.setdefault(hit.group(1), (hit.group(2), content[hit.end() : end]))
    return blocks


def numbers(text: str) -> set[str]:
    flat = THOUSANDS.sub("", fold(text))
    # `23,3%` in the reference and `23.3%` in the chunk are the same number to a reader.
    return {value.replace(",", ".") for value in NUMBERS.findall(flat)}


def fact_readable(text: str, reference: str) -> bool:
    """Is the reference readable in the text the model was shown?"""
    wanted = fold(reference)
    if not wanted:
        return False
    visible = fold(text)
    if wanted in visible:
        return True
    digits = numbers(wanted)
    if digits and digits <= numbers(visible):
        return True
    # A reference copied out of a table loses its punctuation and word order on the way in, so
    # the last measure is how much of its long-word vocabulary survived - not exact wording.
    words = WORDS.findall(wanted)
    return bool(words) and sum(word in visible for word in words) / len(words) >= 0.8


def reference_readable(row: dict) -> bool:
    visible = "\n".join(str(message.get("content") or "") for message in turns(row))
    return fact_readable(visible, str((row.get("meta") or {}).get("reference") or ""))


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
    declared = meta.get("tools_sha256")
    if declared and declared != tools_hash(row):
        # A row whose schema is not the one its own meta names teaches a tool block nobody sends.
        return "tools-mismatch"
    if variant == "give-up" and (meta.get("found_verbatim") or meta.get("found_by_source_chunk")):
        # The corpus carried the answer and the row teaches "stop looking": that is the defect
        # found in `searcher-v2` (28 rows), and it is dropped here for any later delivery too.
        return "give-up-with-evidence"
    if variant == "give-up" and not meta.get("unanswerable"):
        # "There is nothing here" needs a world that has nothing, and `unanswerable` is the record
        # of that world. Without it the row teaches surrender on a corpus that holds the answer.
        return "give-up-without-unanswerable"
    if variant == "stop" and meta.get("unanswerable"):
        # The opposite contradiction, and just as cheap to catch.
        return "stop-in-unanswerable-world"
    blocks = rendered_blocks(row)
    if variant == "give-up" and any(
        document == meta.get("document_id") for document, _ in blocks.values()
    ):
        # `give-up` teaches "this corpus has nothing for this question". A row whose own document
        # is already on screen teaches the opposite verdict on the same screen.
        return "give-up-own-document"
    if variant == "stop":
        source = str(meta.get("source_chunk_id") or "")
        if source not in blocks:
            return "stop-without-source-chunk"
        if not reference_readable(row):
            # `stop` says "the fact is in hand". 85 rows of `search-v9` said so with the reference
            # absent from every fragment shown - a false stop, the error the stand calls worst.
            return "stop-without-fact"
    if variant == "search" and len(str(meta.get("reference") or "").split()) >= 3:
        visible = fold("\n".join(str(message.get("content") or "") for message in turns(row)))
        if fold(str(meta["reference"])) in visible:
            # Searching while the reference is already on screen teaches a loop, not a search.
            return "search-with-reference"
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

    if shape == "search":
        with_id = []
        for path, row in kept:
            if not row_id(row):
                # The cap, the dedupe and the mix sidecar are keyed by id, so a row without one
                # cannot be named and is not a row.
                gate(dropped, "no-row-id")
                continue
            with_id.append((path, row))
        kept = with_id
        # `fact_in_prompt` came from the plain set ("the fact was in the answerer's window") and
        # drifts from what the searcher can see. Recompute it on the delivered prompt and keep the
        # declared value beside it, so nobody gates on a number that was never measured here.
        corrected = 0
        for _, row in kept:
            meta = row["meta"]
            declared = meta.get("fact_in_prompt")
            measured = reference_readable(row)
            if declared is not None:
                meta["fact_in_prompt_declared"] = bool(declared)
                corrected += int(bool(declared) != measured)
            meta["fact_in_prompt"] = measured
            if meta.get("variant") == "give-up":
                # A give-up row is only true in a corpus the document was removed from; the live
                # index still has it (`source_in_index`). Record which document the world lacked,
                # because that is the one thing a server has to reproduce to ask this question.
                meta["excluded_document"] = str(
                    meta.get("excluded_document") or meta.get("document_id") or ""
                )
        dropped["fact-in-prompt-corrected"] += corrected

    best: dict[tuple, tuple[str, dict]] = {}
    for path, row in kept:
        if shape == "search":
            key: tuple = ("id", row_id(row))
        else:
            key = (question_of(row, shape), window_ids(row, shape))
        if key in best:
            gate(dropped, "duplicate-question-and-window")
            continue
        best[key] = (path, row)
    return list(best.values())


def identity_value(row: dict, key: str, shape: str) -> object:
    """Provenance for a search row is read from the row, not from the batch report that made it."""
    meta = row.get("meta") or {}
    declared = meta.get(key)
    if declared is not None:
        return declared
    if shape != "search":
        return None
    if key == "tools_sha256":
        return tools_hash(row)
    if key == "search_k":
        return tool_search_k(row)
    return None


def provenance(rows: list[tuple[str, dict]], shape: str) -> dict[str, dict]:
    """Identity per world: v1 prose and v2 rows are disjoint, so each world has its own corpus."""
    seen: dict[str, dict[str, collections.Counter]] = collections.defaultdict(
        lambda: {key: collections.Counter() for key in PROVENANCE[shape]}
    )
    for _, row in rows:
        meta = row.get("meta") or {}
        world = str(meta.get("world", "v2"))
        for key in PROVENANCE[shape]:
            value = json.dumps(identity_value(row, key, shape), ensure_ascii=False, sort_keys=True)
            seen[world][key][value] += 1
    out: dict[str, dict] = {}
    for world, counters in seen.items():
        for key, counter in counters.items():
            name = key if world == "v2" else f"{world}.{key}"
            out[name] = {"values": dict(counter), "unique": len(counter) <= 1, "world": world}
    return out


def check_splits(
    rows: list[tuple[str, dict]], dropped: collections.Counter, shape: str = "plain"
) -> list[tuple[str, dict]]:
    """A document gets one split; the first row to claim it fixes the map for the whole merge.

    A question gets one split too, and only for `plain`: the same wording asked of two documents
    measures memory of the question, not transfer. `search` rows are exempt because the same
    question is deliberately asked in a corpus that has the document and in one that does not.
    """
    claimed: dict[str, str] = {}
    asked: dict[str, str] = {}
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
        question = question_of(row, shape)
        if shape == "plain" and len(question.split()) >= 3:
            if question in asked and asked[question] != split:
                gate(dropped, "question-in-two-splits")
                continue
            asked.setdefault(question, split)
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
        # The seed picks rows, so the same seed keeps the same rows on every rebuild. It has to
        # read `meta.id`: with the top-level `id` the key was a constant for every shipped row, the
        # stable sort fell back to file order, and the cap became "the first N rows of the file".
        part.sort(key=lambda item: hashlib.sha1(f"{seed}:{row_id(item[1])}".encode()).hexdigest())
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
        part.sort(key=row_id)
        for row in part:
            # `_split` is the builder's own copy of the split and it is not what delivers the row:
            # the file is. They disagreed on 91 rows of the first `search-v9`, so the delivery
            # overwrites the copy instead of shipping two answers to one question.
            row["_split"] = split
        (out / f"{split}.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in part)
        )
    sidecar = []
    for path, row in rows:
        meta = row.get("meta") or {}
        sidecar.append(
            {
                "id": row_id(row),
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
    parser.add_argument(
        "--expect-tools-sha256",
        default=None,
        help="refuse a delivery whose tool schema is not the one the serving plugin sends",
    )
    parser.add_argument(
        "--expect-search-k", type=int, default=None, help="refuse a delivery trained with another k"
    )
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
    merged = check_splits(merged, dropped, shape=args.shape)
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
    if args.shape == "search":
        tools = sorted({identity_value(row, "tools_sha256", args.shape) for _, row in merged})
        budgets = sorted({identity_value(row, "search_k", args.shape) for _, row in merged})
        report["serving"] = {"tools_sha256": tools, "search_k": budgets}
        # The point of an identity is that it can break the run, not that it is printed.
        if args.expect_tools_sha256 and tools != [args.expect_tools_sha256]:
            raise SystemExit(
                f"tools schema {tools} is not the served one {args.expect_tools_sha256}: "
                "the rows would teach a tool block nobody sends"
            )
        if args.expect_search_k is not None and budgets != [args.expect_search_k]:
            raise SystemExit(
                f"search_k {budgets} is not the served {args.expect_search_k}: retrace or repin"
            )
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
