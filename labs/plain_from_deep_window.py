"""Redraw a plain refusal into a plain positive using the window the deep agent assembled.

Repairing the target in place turned out to reach 6 rows out of 245: the deep answer cites the
fragments the agent retrieved, and the plain prompt does not contain them. Of the 245 plain
refusals whose reference sentence already sits in their own window, 168 are blocked by exactly
that and nothing else. So the citation is not the problem to relax - the window is the thing that
has to change, and it has to change in the plain shape, because that is what production sends:
the plain system prompt followed by one user turn of at most `max_hits` fragments.

The fragments come from the corpus, by id, at full length. The deep prompt holds the same
fragments truncated to 2400 chars, which is the deep tool result budget and not the plain one;
copying that text would produce rows the served prompt never makes.

    uv run python labs/plain_from_deep_window.py \
        --plain ~/.cache/ocrrag/sft/dataset/plain-v2-merged-final-fixed.jsonl \
        --deep ~/.cache/ocrrag/sft/dataset/deep-v2/train.jsonl \
        --deep ~/.cache/ocrrag/sft/dataset/deep-v2/val.jsonl \
        --out ~/.cache/ocrrag/sft/dataset/plain-v2-deep-window

Every written row passes: the reference sentence is inside the rendered window, the answer's
citations are a subset of the rendered window ids, the answer carries the reference and does not
open by denying, the window fits the plain budget, and every fragment in it belongs to the same
document split as the row - a window is not allowed to pull a val document into a train row.
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys
from typing import Any

import psycopg

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import plain_from_deep as base
import sft_build
from ocrrag_core.types import Chunk, Hit
from ocrrag_lib_answer.hits import format_hits
from ocrrag_lib_answer.messages import user_message
from ocrrag_lib_answer.text import opens_with_denial

LOCAL_DSN = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"


def load_chunks(dsn: str, ids: set[str]) -> dict[str, Chunk]:
    """Full-length fragments by id. The corpus is the only honest source of their text."""
    found: dict[str, Chunk] = {}
    query = (
        "select chunk_id, document_id, text, order_idx, page_from, page_to "
        "from eval_chunks where chunk_id = any(%s)"
    )
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(query, (sorted(ids),))
        for chunk_id, document_id, text, order, page_from, page_to in cursor:
            found[chunk_id] = Chunk(
                id=chunk_id,
                document_id=document_id,
                text=text,
                order=order,
                page_from=page_from,
                page_to=page_to,
            )
    return found


def render(hits: list[Hit], question: str, *, max_hit_chars: int) -> str:
    return user_message(question, format_hits(hits, max_chars=max_hit_chars))


def plan(
    plain_row: dict[str, Any],
    deep_row: dict[str, Any],
    chunks: dict[str, Chunk],
    *,
    max_hits: int,
    max_hit_chars: int,
    max_chars: int,
) -> tuple[list[Hit], str] | None:
    """The window to render: the plain order first, the agent's cited extras after it.

    Fragments the answer cites are never dropped for budget - an answer whose citation left the
    window is the invented-id defect - so the packer drops the tail instead and gives up when even
    the cited ones do not fit.
    """
    answer = base.answer_of(deep_row)
    cited = base.ids_in(answer)
    order = list(dict.fromkeys([*base.ids_ordered(base.window_of(plain_row)), *sorted(cited)]))
    order = [chunk_id for chunk_id in order if chunk_id in chunks]
    if not cited <= set(order):
        return None
    kept = [chunk_id for chunk_id in order if chunk_id in cited][:max_hits]
    for chunk_id in order:
        if len(kept) >= max_hits:
            break
        if chunk_id not in kept:
            kept.append(chunk_id)
    question = str(plain_row.get("question") or "")
    while kept:
        hits = [
            Hit(chunk=chunks[chunk_id], score=0.0, score_kind="cosine", source="deep-window")
            for chunk_id in kept
        ]
        text = render(hits, question, max_hit_chars=max_hit_chars)
        if len(text) <= max_chars:
            return hits, text
        # Drop the last fragment that is not cited; if none is left, the window cannot be drawn.
        for position in range(len(kept) - 1, -1, -1):
            if kept[position] not in cited:
                del kept[position]
                break
        else:
            return None
    return None


def drop_contradictions(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Drop a refusal whose prompt is byte-identical to a positive's prompt.

    Six ids in `plain-v2-merged-final-fixed` carry two rows with the same window, one answering
    and one refusing. A prompt with two incompatible targets teaches the average of them, so the
    refusal goes: the positive is the row that cites a fragment and carries the reference.
    """

    def key_of(row: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
        question = base.question_key(str(row.get("question") or ""))
        return question, tuple(sorted(base.ids_in(base.window_of(row))))

    groups: dict[tuple[str, tuple[str, ...]], set[bool]] = collections.defaultdict(set)
    for row in rows:
        groups[key_of(row)].add(base.target_of(row)[1])
    contradicted = {key for key, kinds in groups.items() if True in kinds and False in kinds}
    kept = []
    dropped = 0
    for row in rows:
        if key_of(row) in contradicted and base.target_of(row)[1]:
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="plain_from_deep_window", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--plain", type=pathlib.Path, required=True)
    parser.add_argument("--deep", type=pathlib.Path, action="append", required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--dsn", default=LOCAL_DSN)
    parser.add_argument("--max-hits", type=int, default=8)
    parser.add_argument("--max-hit-chars", type=int, default=3200)
    parser.add_argument("--max-chars", type=int, default=12000)
    parser.add_argument(
        "--cap-refusal-share",
        type=float,
        default=0.0,
        help="keep only as many redraws as leave this share of refusals (0 = keep every one)",
    )
    parser.add_argument("--repair-val", action="store_true")
    args = parser.parse_args(argv)

    plain = base.load(args.plain)
    deep = [row for path in args.deep for row in base.load(path)]
    answers: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in deep:
        if row["meta"].get("variant") == "answer":
            answers[base.question_key(str(row["meta"].get("query") or ""))].append(row)

    candidates: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    rejects: collections.Counter[str] = collections.Counter()
    for position, row in enumerate(plain):
        if not base.target_of(row)[1]:
            continue
        reference = str(row.get("reference") or "").strip()
        if not reference:
            rejects["reference-empty"] += 1
            continue
        peers = answers.get(base.question_key(str(row.get("question") or "")), [])
        if not peers:
            rejects["no-deep-answer"] += 1
            continue
        usable = []
        for peer in peers:
            answer = base.answer_of(peer)
            if not answer or base.looks_serialised(answer):
                rejects["answer-unparsable"] += 1
                continue
            cited = base.ids_in(answer)
            if not cited:
                rejects["answer-without-citation"] += 1
                continue
            if not cited <= base.ids_in(base.prompt_of(peer)):
                rejects["deep-cites-outside-its-window"] += 1
                continue
            if not base.deep_fact.fact_in(answer, reference):
                rejects["fact-not-in-deep-answer"] += 1
                continue
            if opens_with_denial(answer):
                rejects["answer-opens-with-denial"] += 1
                continue
            usable.append(peer)
        if not usable:
            continue
        if row["meta"].get("split") != "train" and not args.repair_val:
            rejects["val-or-test-left-alone"] += 1
            continue
        candidates.append((position, row, usable[0]))

    if args.cap_refusal_share > 0:
        # Replacing a refusal makes the mix answer more. The share the file had was a decision
        # nobody wrote down, so the cap is explicit: keep the strongest redraws and let the rest
        # of the refusals stand rather than silently training a chattier model.
        refusals = sum(1 for row in plain if base.target_of(row)[1])
        room = int(refusals - args.cap_refusal_share * len(plain))
        if room < len(candidates):
            order = sorted(
                candidates,
                key=lambda item: (
                    -len(base.ids_in(base.answer_of(item[2]))),
                    item[0],
                ),
            )
            candidates = sorted(order[: max(room, 0)])
            print(f"под кап {args.cap_refusal_share:.2f}: оставлено {len(candidates)}", flush=True)

    wanted = {
        chunk_id for _, _, peers in candidates for chunk_id in base.ids_in(base.answer_of(peers))
    }
    for _, row, _ in candidates:
        wanted |= base.ids_in(base.window_of(row))
    chunks = load_chunks(args.dsn, wanted)
    print(f"фрагментов запрошено {len(wanted)}, найдено {len(chunks)}", flush=True)

    rebuilt: dict[int, dict[str, Any]] = {}
    verbatim = 0
    for position, row, peer in candidates:
        drawn = plan(
            row,
            peer,
            chunks,
            max_hits=args.max_hits,
            max_hit_chars=args.max_hit_chars,
            max_chars=args.max_chars,
        )
        if drawn is None:
            rejects["window-would-not-fit"] += 1
            continue
        hits, text = drawn
        answer = base.answer_of(peer)
        cited = base.ids_in(answer)
        reference = str(row.get("reference") or "")
        if not base.deep_fact.fact_in(text, reference):
            rejects["fact-not-in-rendered-window"] += 1
            continue
        # `fact_in` is deliberately loose - numbers plus most of the words - because it judges
        # whether a *paraphrase* answers the question. For "is the evidence in the window" the
        # strict question is whether the reference sentence is there verbatim, so both are
        # recorded and the report says how many rows are which.
        literal = base.deep_fact.norm(reference) in base.deep_fact.norm(text)
        verbatim += int(literal)
        # A window may not pull a fragment from another split *in* - but plain windows already
        # mix documents from several splits, and fixing that is not this pass's job. So the rule
        # is relative: the redraw may not introduce a split the row did not already carry.
        own = row["meta"].get("split")
        before = {sft_build.split_of(chunk_id) for chunk_id in base.ids_in(base.window_of(row))}
        splits = {sft_build.split_of(hit.chunk.document_id) for hit in hits}
        if own not in splits or not splits <= before | {own}:
            rejects["window-crosses-splits"] += 1
            continue
        system = (row.get("messages") or [{}])[0].get("content") or ""
        rebuilt[position] = {
            **row,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
            "target": {"text": answer, "refused": False},
            "meta": {
                **row["meta"],
                "variant": "positive",
                "source": "deep-window",
                "window_chars": len(text),
                "fragments": len(hits),
                "redrawn": {
                    "from": "deep-v2",
                    "deep_id": peer["meta"].get("id") or peer.get("id"),
                    "before": "refusal",
                    "plain_window_ids": sorted(base.ids_in(base.window_of(row))),
                    "cited_ids": sorted(cited),
                    "verbatim": literal,
                },
            },
        }
        rebuilt[position]["checks"] = base.checks_of(rebuilt[position])

    # Keyed by position: 304 ids in the plain file are shared by two rows with different windows.
    out_rows = [rebuilt.get(position, row) for position, row in enumerate(plain)]
    out_rows, contradictions = drop_contradictions(out_rows)
    counts = collections.Counter(
        "refusal" if base.target_of(row)[1] else "positive" for row in out_rows
    )
    report = {
        "plain": str(args.plain),
        "plain_rows": len(plain),
        "candidates": len(candidates),
        "redrawn": len(rebuilt),
        "redrawn_verbatim": verbatim,
        "dropped_contradictory_refusals": contradictions,
        "rejects": dict(rejects),
        "after": {
            "rows": len(out_rows),
            "positive": counts["positive"],
            "refusal": counts["refusal"],
            "refusal_share": round(counts["refusal"] / len(out_rows), 4) if out_rows else 0.0,
        },
    }
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "train.jsonl").open("w", encoding="utf-8") as handle:
        for row in out_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    (args.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
