"""Rebuild the window of a refusal whose own window held the answer.

Half the refusal column was unusable: the target says "во фрагментах нет сведений", while the
window quotes `meta.reference` verbatim. No training can satisfy that pair, so `sft_merge` drops
those rows. Dropping is safe for train, where 1200 positives remain, but it leaves the test split
with 22 refusals out of the original 45 - and 22 rows cannot tell 0.80 from 0.90, which is the whole
question the sufficiency judge has to answer.

The repair is not a new teacher call. The question, the reference and the refusal target are already
paid for; only the *window* is wrong, and a window is free to rebuild: the local retriever searches
once, and every fragment that still holds the answer is removed. The target stays byte for byte.

This is a substitution, which is what the builder does for a negative anyway: the same question
against a window where the fact cannot be. What differs is that the check is `contains` on every
fragment, not `fact_in` - a narrative reference ("доход может формироваться за счет комиссий…")
has no numbers, and `fact_in` answers "no fact" for it while the sentence sits in plain sight.

Nothing is deleted. A row whose window cannot be cleaned (fewer than three fragments left, or the
reference document itself on top) is written to `<out>-unrebuilt.jsonl` with the reason.

    uv run python labs/sft_rebuild_negatives.py \
        --rejected ~/.cache/ocrrag/sft/dataset/plain-v2-clean-rejected.jsonl \
        --out ~/.cache/ocrrag/sft/dataset/plain-v2-rebuilt.jsonl --split test
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import sft_build  # noqa: E402
import sft_rig  # noqa: E402
from ocrrag_core import load_spec, pack  # noqa: E402
from ocrrag_core.pipeline import Pipeline  # noqa: E402

# A rebuilt window must not be a different task from a served one: production sends up to eight
# fragments, so dropping the one that held the answer is allowed only while at least this many stay.
MIN_FRAGMENTS = 3


def question_of(row: dict[str, Any]) -> str:
    """The question lives in the user message, which is also the prompt that was served."""
    for message in row.get("messages") or []:
        if message.get("role") == "user":
            text = str(message.get("content") or "")
            head = re.match(r"^Вопрос:\s*(.+?)(?:\n\n|$)", text, re.S)
            if head:
                return head.group(1).strip()
            return text.strip().splitlines()[0] if text.strip() else ""
    return str(row.get("question") or "").strip()


def clean(window: list[Any], reference: str, own_document: str) -> list[Any]:
    """Fragments that cannot be the answer: not from the source document, no reference inside."""
    return [
        hit
        for hit in window
        if hit.chunk.document_id != own_document
        and not sft_build.contains(hit.chunk.text, reference)
    ]


async def main() -> int:
    parser = argparse.ArgumentParser(
        prog="sft_rebuild_negatives", description=__doc__.splitlines()[0]
    )
    parser.add_argument(
        "--rejected", required=True, help="rows dropped by the refusal-on-visible-fact gate"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--split", default="", help="train, val or test; empty means every row")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in Path(args.rejected).expanduser().read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if args.split:
        rows = [
            row for row in rows if sft_build.split_of(str(row["meta"]["document_id"])) == args.split
        ]
    if args.limit:
        rows = rows[: args.limit]
    print(f"строк к пересборке: {len(rows)}")

    spec = load_spec(sft_rig.render_spec())
    rebuilt: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    reasons: collections.Counter[str] = collections.Counter()

    async with await Pipeline.build(spec, sft_rig.registry()) as pipeline:
        builder = sft_build.Builder(spec, pipeline)
        for index, row in enumerate(rows, 1):
            meta = row["meta"]
            question = question_of(row)
            reference = str(row.get("reference") or "")
            own_document = str(meta.get("document_id") or "")
            if not question or not reference:
                reasons["no question or no reference"] += 1
                refused.append(
                    {**row, "rebuild": {"ok": False, "why": "no question or no reference"}}
                )
                continue

            hits = await pipeline.retrieve(question, k=spec.options.retrieve.k)
            # Filter, then pack. Packing first gave the window eight fragments, the filter took
            # five of them, and the row went out with three - a shape production never sends, and
            # for a refusal model a shortcut straight to "fewer fragments means refuse".
            safe = clean(hits, reference, own_document)
            kept = pack(
                safe,
                max_per_document=spec.options.answer.context.max_per_document,
                reorder=spec.options.answer.context.reorder,
            )
            messages, shown = builder.messages(question, kept)
            why = ""
            if len(shown) < MIN_FRAGMENTS:
                why = f"only {len(shown)} clean fragments"
            elif sft_build.contains("\n".join(m["content"] for m in messages[1:]), reference):
                why = "reference survived the rebuild"
            # A refusal that cites a fragment is not a refusal the prompt allows: it forbids any
            # `[id]` in a refusal answer, and "X is named [id] but the functions are absent" is a
            # partial answer, which the prompt sends the other way (`refusal: false`). The target
            # was paid for by an older builder; this is the schema check, not a wording one.
            citation = "[" in str((row.get("target") or {}).get("text") or "")
            if citation and not why:
                why = "refusal target cites a fragment"
            if why:
                reasons[why] += 1
                refused.append({**row, "rebuild": {"ok": False, "why": why}})
                continue

            system = messages[0]["content"]
            sha = hashlib.sha256(system.encode()).hexdigest()[:16]
            rebuilt.append(
                {
                    **row,
                    "messages": messages,
                    "meta": {
                        **meta,
                        "variant": "refusal",
                        "usable": True,
                        "fragments": len(shown),
                        "window_chars": sum(len(m["content"]) for m in messages[1:]),
                        "rebuilt_from_visible_fact": True,
                        "rebuilt_fragments": shown[:8],
                        "system_prompt_sha": sha,
                    },
                }
            )
            chunk = str(meta.get("chunk_id", ""))[:8]
            print(f"[{index}/{len(rows)}] {chunk} фрагментов {len(shown)}, sha {sha}")

    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rebuilt), encoding="utf-8"
    )
    side = out.with_name(out.stem + "-unrebuilt.jsonl")
    side.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in refused), encoding="utf-8"
    )
    print(f"\nпересобрано {len(rebuilt)}, не вышло {len(refused)}")
    for reason, count in reasons.most_common():
        print(f"  {count:4d}  {reason}")
    shas = collections.Counter(row["meta"]["system_prompt_sha"] for row in rebuilt)
    print(f"system prompt: {dict(shas)}")
    print(f"записано: {out} и {side}")
    return 0


if __name__ == "__main__":
    import asyncio

    raise SystemExit(asyncio.run(main()))
