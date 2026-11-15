"""Re-window a built dataset to the shape production serves, without paying for answers again.

The first 1356 rows were built with `max_context_chars: 24000`, seven fragments a prompt;
production now serves 12000, and on the recorded windows the fragment holding the fact
survives that cut in 87.6% of rows. So most rows can be *re-packaged* rather than
regenerated: the prompt is rebuilt from the same hits with the served budget, and only the
rows whose cited fragment no longer fits are marked for a fresh answer.

Nothing here invents data. A row whose citations all survive keeps its target byte for byte
and gets `checks` recomputed; a row that loses a citation keeps its target too (deleting
paid data is not a repair) and is flagged `needs_repair` with the ids that did not fit.

    uv run python labs/sft_repack.py --dataset ~/.cache/ocrrag/sft/dataset/plain-v1.jsonl
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import sft_build  # noqa: E402
import sft_runs  # noqa: E402
from ocrrag_core import Chunk, Hit  # noqa: E402
from ocrrag_lib_answer import select_hits, user_message  # noqa: E402

CITATION = re.compile(r"\[([0-9a-f]{16})\]")


def windows() -> dict[str, dict[str, Any]]:
    """Every window any run ever recorded, keyed by the chunk the question was made from."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(sft_runs.ROOT.glob("*/windows.jsonl")):
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("hits"):
                found.setdefault(record["chunk_id"], record)
    return found


def hits_of(record: dict[str, Any]) -> list[Hit]:
    return [
        Hit(
            chunk=Chunk(
                id=hit["chunk_id"],
                document_id=hit["document_id"],
                text=hit["text"],
                order=index,
                page_from=hit["page_from"],
                page_to=hit["page_to"],
            ),
            score=hit["score"],
            score_kind=hit["score_kind"],
        )
        for index, hit in enumerate(record["hits"])
    ]


def repack(
    row: dict[str, Any],
    record: dict[str, Any],
    *,
    max_hits: int,
    max_hit_chars: int,
    max_chars: int,
) -> dict[str, Any]:
    hits = hits_of(record)
    selection = select_hits(
        hits, max_hits=max_hits, max_hit_chars=max_hit_chars, max_chars=max_chars
    )
    shown_text, shown = selection.text, list(selection.hits)
    shown_ids = [hit.chunk.id for hit in shown]
    question = row["question"]
    system = next(
        (message["content"] for message in row["messages"] if message["role"] == "system"), ""
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_message(question, shown_text)},
    ]
    cited = CITATION.findall((row.get("target") or {}).get("text") or "")
    missing = [chunk_id for chunk_id in cited if chunk_id not in shown_ids]
    chunk_id = row["meta"]["chunk_id"]
    position = shown_ids.index(chunk_id) if chunk_id in shown_ids else None
    meta = dict(row["meta"])
    meta["source_position"] = position
    # A repack cannot tell a near-miss refusal from an unrelated one: the substitute window
    # was chosen when the row was built and its titles are not in the run log. Naming it
    # "empty" would be a guess, so the category stays neutral and the *new* rows carry it.
    meta["category"] = (
        sft_build.category_of(
            kind=meta.get("kind", ""),
            reference=row.get("reference") or "",
            variant=meta["variant"],
            position=position,
            same_topic=True,
        )
        if meta.get("variant") == "positive"
        else "refusal"
    )
    meta["window_chars"] = len(shown_text)
    meta["fragments"] = len(shown_ids)
    checks = dict(row.get("checks") or {})
    checks["source_in_window"] = chunk_id in shown_ids
    checks["source_cited"] = bool(cited) and not missing
    out = dict(row)
    out["messages"] = messages
    out["meta"] = meta
    out["checks"] = checks
    if missing:
        # Kept, not dropped: the answer was paid for and is still a valid example of what the
        # teacher said about *some* window. What changed is that this window is no longer
        # reproducible, so the row must be re-asked before it can be trained on.
        out["meta"]["needs_repair"] = missing
        # The window this row was asked on is not the window we serve: until it is re-asked the
        # row must not reach training, or the model learns an answer production cannot produce.
        out["meta"]["usable"] = False
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sft_repack", description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=None, help="default: <dataset>-w12k.jsonl")
    parser.add_argument("--max-hits", type=int, default=8, dest="max_hits")
    parser.add_argument("--max-hit-chars", type=int, default=3200, dest="max_hit_chars")
    parser.add_argument("--max-chars", type=int, default=12000, dest="max_chars")
    args = parser.parse_args(argv)

    rows = [json.loads(line) for line in args.dataset.read_text().splitlines() if line.strip()]
    found = windows()
    out_path = args.out or args.dataset.with_name(args.dataset.stem + "-w12k.jsonl")
    kept, repaired, unmatched = 0, 0, 0
    categories: collections.Counter[str] = collections.Counter()
    positions: collections.Counter[str] = collections.Counter()
    fragments: collections.Counter[int] = collections.Counter()
    chars: list[int] = []
    with out_path.open("w", encoding="utf-8") as sink:
        for row in rows:
            record = found.get(row["meta"]["chunk_id"])
            if record is None:
                unmatched += 1
                sink.write(json.dumps(row, ensure_ascii=False) + "\n")
                continue
            made = repack(
                row,
                record,
                max_hits=args.max_hits,
                max_hit_chars=args.max_hit_chars,
                max_chars=args.max_chars,
            )
            if made["meta"].get("needs_repair"):
                repaired += 1
            else:
                kept += 1
            categories[made["meta"]["category"]] += 1
            positions[str(made["meta"]["source_position"])] += 1
            fragments[made["meta"]["fragments"]] += 1
            chars.append(made["meta"]["window_chars"])
            sink.write(json.dumps(made, ensure_ascii=False) + "\n")
            sink.flush()

    print(f"rows: {len(rows)}, repacked: {kept}, needing a new answer: {repaired}")
    if unmatched:
        print(f"rows with no recorded window (left untouched): {unmatched}")
    print(f"categories: {dict(sorted(categories.items()))}")
    print(f"source position in the served window: {dict(sorted(positions.items()))}")
    print(f"fragments per prompt: {dict(sorted(fragments.items()))}")
    if chars:
        print(f"prompt window chars: mean {sum(chars) // len(chars)}, max {max(chars)}")
    print(f"written: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
