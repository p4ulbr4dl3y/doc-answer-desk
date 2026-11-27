"""Select the final v1 draft from validated rows and split it page-disjoint.

Quotas keep the set close to v0 in type mix and prefer two-quote rows, so completeness gets
measured. The hard slice (gold outside dense top-40) is *not* padded to a minimum: the draft
does not contain enough such rows, and buying the number by swapping quotas would trade the
set's representativeness for a headline figure. Hard rows are still capped, so the benchmark
does not become a test of one failure mode.

Usage:
    uv run python labs/golden_finalize.py \
        --rows /tmp/opencode/golden-v1/accepted.jsonl \
        --ranks /tmp/opencode/golden-v1/ranks.json \
        --out data/golden/distill-subset30-v1.jsonl \
        --labels data/golden/distill-subset30-v1.labels.json
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

TOTAL_ANSWERABLE = 200
TOTAL_REFUSALS = 50
AMBIGUOUS_GOLD = 4
TYPES = {"fact": 80, "numeric": 40, "table": 24, "multi_hop": 30, "short": 26}
MIN_MULTI_QUOTE_SHARE = 0.33
HARD_MAX_SHARE = 0.40
DEV_SHARE = 0.6
SEED = 20261030


def component_key(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(sorted({(item["document_id"], str(item.get("page"))) for item in row["evidence"]}))


def documents(row: dict[str, Any]) -> list[str]:
    return sorted({item["document_id"] for item in row.get("evidence") or []})


class Union:
    def __init__(self) -> None:
        self.parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(self, item: tuple[str, str]) -> tuple[str, str]:
        self.parent.setdefault(item, item)
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def join(self, items: list[tuple[str, str]]) -> None:
        if not items:
            return
        first = self.find(items[0])
        for item in items[1:]:
            other = self.find(item)
            if other != first:
                self.parent[other] = first


def select(rows: list[dict[str, Any]], ranks: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill type quotas, preferring two-quote rows and hard rows within each type.

    Type quotas come from v0's mix, but they are not sacred: a document set can simply not
    offer 24 table questions. When a type is short, the slots go to the rows that are rarest
    in the draft (two-quote first, so completeness gets measured), not to padding the same
    type with weaker rows.
    """
    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_type[row["type"]].append(row)

    def order(row: dict[str, Any]) -> tuple[bool, bool, str]:
        # False sorts before True: rows with two quotes come first, then the hard ones.
        return (
            len(row["evidence"]) <= 1,
            not ranks.get(row["id"], {}).get("hard", False),
            row["id"],
        )

    for pool in by_type.values():
        pool.sort(key=order)

    chosen: list[dict[str, Any]] = []
    for kind, quota in TYPES.items():
        pool = by_type.get(kind, [])
        chosen.extend(pool[:quota])
        if len(pool) < quota:
            print(f"  short on {kind}: {len(pool)} of {quota}")

    while len(chosen) < TOTAL_ANSWERABLE:
        rest = [row for row in rows if row not in chosen and row["type"] in TYPES]
        if not rest:
            break
        rest.sort(key=order)
        chosen.append(rest[0])

    # Hard rows sort first inside each type pool, so a draft rich in them would fill the
    # quotas with a single failure mode. Cap the slice and hand the excess slots back to
    # non-hard rows of the same type. On this draft the cap is never reached - it is a guard
    # for the next one, not a knob that shaped these 250 rows.
    cap = int(HARD_MAX_SHARE * TOTAL_ANSWERABLE)
    hard = [row for row in chosen if ranks.get(row["id"], {}).get("hard")]
    for row in hard[cap:]:
        swap = next(
            (
                candidate
                for candidate in by_type[row["type"]]
                if candidate not in chosen and not ranks.get(candidate["id"], {}).get("hard")
            ),
            None,
        )
        if swap is not None:
            chosen[chosen.index(row)] = swap

    # Every document in the draft must stay in the set: a corpus document with no row is a
    # blind spot the benchmark cannot report. Quota order prefers two-quote rows, so a
    # document that only got single-quote rows can lose all of them to the tie-break; here it
    # gets one slot back, taken from the most over-represented document of the same type.
    covered = Counter(document for row in chosen for document in documents(row))
    for row in rows:
        document = documents(row)[0] if documents(row) else None
        if document is None or document in covered or row["type"] not in TYPES:
            continue
        if row in chosen:
            continue
        pool = [
            candidate
            for candidate in chosen
            if candidate["type"] == row["type"]
            and not ranks.get(candidate["id"], {}).get("hard")
            and all(covered[item] > 1 for item in documents(candidate))
        ]
        if not pool:
            print(f"  cannot make room for {document}: no same-type victim")
            continue
        victim = min(
            pool,
            key=lambda candidate: (
                -max(covered[item] for item in documents(candidate)),
                len(candidate["evidence"]) > 1,
                candidate["id"],
            ),
        )
        chosen[chosen.index(victim)] = row
        for item in documents(victim):
            covered[item] -= 1
        for item in documents(row):
            covered[item] += 1
        print(f"  coverage: {document} replaces {victim['id']} ({victim['type']})")
    return chosen


def split_rows(rows: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    """Page components, largest first, each to the side that is currently behind."""
    union = Union()
    for row in rows:
        if not row.get("evidence"):
            continue
        union.join([(item["document_id"], str(item.get("page"))) for item in row["evidence"]])

    components: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if not row.get("evidence"):
            continue
        root = union.find((row["evidence"][0]["document_id"], str(row["evidence"][0].get("page"))))
        components[root].append(row)

    order = sorted(components.items(), key=lambda item: (-len(item[1]), item[0]))
    random.Random(seed).shuffle(order)
    order.sort(key=lambda item: -len(item[1]))

    target_dev = int(DEV_SHARE * len(rows))
    dev: list[dict[str, Any]] = []
    heldout: list[dict[str, Any]] = []
    for _, group in order:
        if len(dev) + len(group) <= target_dev * 1.05:
            dev.extend(group)
        else:
            heldout.extend(group)
    for row in dev:
        row["split"] = "dev"
    for row in heldout:
        row["split"] = "heldout"
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", default="/tmp/opencode/golden-v1/accepted.jsonl")
    parser.add_argument("--ranks", default="/tmp/opencode/golden-v1/ranks.json")
    parser.add_argument("--out", default="data/golden/distill-subset30-v1.jsonl")
    parser.add_argument("--labels", default="data/golden/distill-subset30-v1.labels.json")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()

    rows = [json.loads(line) for line in Path(args.rows).read_text(encoding="utf-8").splitlines()]
    ranks = {row["id"]: row for row in json.loads(Path(args.ranks).read_text())["rows"]}

    answerable = [row for row in rows if row["type"] != "refusal"]
    refusals = [row for row in rows if row["type"] == "refusal"]

    # A quote that no chunk of this ingest contains is a defect of the row or of the chopper,
    # not a hard question: the resolver marks nothing, and the metric would have no gold at
    # all. Those rows are dropped here and the count is printed, never silently selected.
    unresolved = [
        row["id"] for row in answerable if not (ranks.get(row["id"], {}) or {}).get("gold_chunks")
    ]
    if unresolved:
        print(f"  dropping {len(unresolved)} answerable rows with no chunk: {unresolved[:8]}")
        answerable = [row for row in answerable if row["id"] not in set(unresolved)]

    # A quote that sits in nine or twenty chunks is not a label, it is a template repeated by
    # the document: the metric would score "find any copy of this line", and one row would
    # carry ten times the weight of another in nDCG. Rows with more than AMBIGUOUS_GOLD hits
    # are dropped by name, because extending the quote is a human decision.
    ambiguous = [
        row["id"]
        for row in answerable
        if len((ranks.get(row["id"], {}) or {}).get("gold_chunks") or []) > AMBIGUOUS_GOLD
    ]
    if ambiguous:
        print(f"  dropping {len(ambiguous)} rows with an ambiguous quote: {ambiguous}")
        answerable = [row for row in answerable if row["id"] not in set(ambiguous)]
    selected = select(answerable, ranks)
    split_rows(selected, args.seed)

    # Refusals carry no page, so they cannot ride the page components; split them separately
    # in the same dev share, otherwise one side would be all answerable and the refusal
    # metric would be undefined on the other.
    refusals.sort(key=lambda row: row["id"])
    picked = refusals[:TOTAL_REFUSALS]
    random.Random(args.seed).shuffle(picked)
    dev_refusals = round(DEV_SHARE * len(picked))
    for index, row in enumerate(picked):
        row["split"] = "dev" if index < dev_refusals else "heldout"
    selected.extend(picked)
    if len(refusals) < TOTAL_REFUSALS:
        print(f"  short on refusals: {len(refusals)} of {TOTAL_REFUSALS}")

    # Stable order: type, then document, then original id, so the file is reproducible.
    selected.sort(
        key=lambda row: (
            row["type"],
            row["evidence"][0]["document_id"] if row.get("evidence") else "",
            row["id"],
        )
    )
    draft_ids = [row["id"] for row in selected]
    for number, row in enumerate(selected, start=1):
        row["id"] = f"gs1-{number:03d}"

    out = Path(args.out)
    out.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in selected) + "\n", encoding="utf-8"
    )

    labels = {
        row["id"]: {
            "type": row["type"],
            "split": row["split"],
            "quotes": len(row.get("evidence") or []),
            "documents": sorted({item["document_id"] for item in row.get("evidence") or []}),
            "hard": bool(ranks.get(source, {}).get("hard")),
            "dense_rank": ranks.get(source, {}).get("dense_rank"),
            "lexical_rank": ranks.get(source, {}).get("lexical_rank"),
            "lexical_only": bool(ranks.get(source, {}).get("lexical_only")),
            "draft_id": source,
        }
        for row, source in zip(selected, draft_ids, strict=True)
    }
    Path(args.labels).write_text(
        json.dumps(labels, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )

    # The set's own contract, checked on the file that was just written rather than assumed:
    # ids are unique, and no (document, page) pair sits on both sides of the split.
    ids = [row["id"] for row in selected]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate ids after renumbering")
    pages: dict[str, dict[str, set[str]]] = {"dev": set(), "heldout": set()}
    for row in selected:
        for item in row.get("evidence") or []:
            pages[row["split"]].add((item["document_id"], str(item.get("page"))))
    crossing = pages["dev"] & pages["heldout"]
    if crossing:
        sample = sorted(crossing)[:3]
        raise SystemExit(f"{len(crossing)} (document, page) pairs cross the split: {sample}")

    types = Counter(row["type"] for row in selected)
    evidence = Counter(len(row.get("evidence") or []) for row in selected)
    answerable_selected = len(selected) - types["refusal"]
    multi = sum(count for quotes, count in evidence.items() if quotes > 1)
    hard = sum(1 for row in selected if labels[row["id"]]["hard"])
    print(f"selected {len(selected)}: {dict(sorted(types.items()))}")
    print(f"evidence per row {dict(sorted(evidence.items()))}")
    print(f"two-quote rows {multi} ({multi / max(1, answerable_selected):.1%} of answerable)")
    print(f"hard {hard} ({hard / max(1, answerable_selected):.1%} of answerable)")
    for side in ("dev", "heldout"):
        rows_side = [row for row in selected if row["split"] == side]
        hard_side = sum(1 for row in rows_side if labels[row["id"]]["hard"])
        multi_side = sum(1 for row in rows_side if len(row.get("evidence") or []) > 1)
        print(f"  {side}: {len(rows_side)} rows, {hard_side} hard, {multi_side} two-quote")
    print(f"written: {args.out}")
    print(f"written: {args.labels}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
