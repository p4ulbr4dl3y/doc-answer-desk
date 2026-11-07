"""Turn deep traces into fixed plain labels: the refusal was wrong, the trace has the answer.

`plain-v2` teaches refusal on 888 rows. On 245 of them the reference sentence sits in the window
that came with the row - the model was trained to deny a fact lying in front of it, and produced
exactly that in production, which is why the deep agent was built. The deep dataset covers the
same questions and, for 509 of the (plain row x deep row) pairs, carries an answer whose citations
resolve to fragments inside that same plain window.

So the cheap half of "reuse the deep answers" needs no new rows, no new windows and no new split:
keep the prompt, replace the target, re-verify with the same readers the product uses.

    uv run python labs/plain_from_deep.py \
        --plain ~/.cache/ocrrag/sft/dataset/plain-v2-merged-final-fixed.jsonl \
        --deep ~/.cache/ocrrag/sft/dataset/deep-v2/train.jsonl \
        --deep ~/.cache/ocrrag/sft/dataset/deep-v2/val.jsonl \
        --out ~/.cache/ocrrag/sft/dataset/plain-v2-deep-repair

A repaired row is only written when all of this holds:

1. the plain target is a refusal (`refused is True`) - a positive is never overwritten;
2. `fact_in(plain window, reference)` - the evidence is in the prompt the row already has, so the
   answer is checkable against text the model can see;
3. the deep answer cites at least one fragment, all of it inside the deep window;
4. `fact_in(deep answer, reference)` - the answer carries the sentence, not a paraphrase;
5. the deep answer's citations are a subset of the *plain* window ids - otherwise the new target
   points at a fragment the prompt does not contain, which is the invented-citation defect;
6. `opens_with_denial(deep answer)` is false - an answer that starts by denying is not a positive;
7. one repair per plain row; among several qualifying deep rows the one citing the most of the
   plain window wins, then the one from the same document.

Rows are repaired in train by default. Val and test labels are reported but left alone unless
`--repair-val` is passed: changing them silently would make every previous number on this stand
uncomparable, and that trade has to be made deliberately.
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import pathlib
import re
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import deep_fact
from ocrrag_lib_answer.text import opens_with_denial

CHUNK_ID = re.compile(r"\[([0-9a-f]{16})\]")
REPAIRABLE_SPLITS = ("train",)


def load(path: pathlib.Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def target_of(row: dict[str, Any]) -> tuple[str, bool]:
    """`target` as (text, refused). Some runs wrote a dict, some the `repr` of one."""
    raw = row.get("target")
    if isinstance(raw, str):
        try:
            raw = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return raw, False
    if isinstance(raw, dict):
        return str(raw.get("text") or ""), raw.get("refused") is True
    return str(raw or ""), False


def window_of(row: dict[str, Any]) -> str:
    messages = row.get("messages") or []
    return "\n".join(str(message.get("content") or "") for message in messages[1:])


def prompt_of(row: dict[str, Any]) -> str:
    return "\n".join(str(message.get("content") or "") for message in (row["prompt"] or []))


def ids_in(text: str) -> set[str]:
    return {match.group(1) for match in CHUNK_ID.finditer(text)}


def ids_ordered(text: str) -> list[str]:
    """The ids in the order the prompt shows them. Sets are not stable across processes, and a
    window assembled from set order changed the row count between two identical runs."""
    return list(dict.fromkeys(match.group(1) for match in CHUNK_ID.finditer(text)))


def question_key(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def answer_of(deep_row: dict[str, Any]) -> str:
    """The assistant text of a deep row.

    Every one of the 559 answer rows in `deep-v2` stores `completion` as a *list of messages*, so
    `str(completion)` yields the `repr` of that list. It passed the loose `fact_in` gate - the
    numbers and most of the words were still in the serialised string - and 406 redrawn goals
    were the repr. Hence the explicit shape handling and the serialised-data check below.
    """
    raw = deep_row.get("completion")
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        parts = [
            str(message.get("content") or "")
            for message in raw
            if isinstance(message, dict) and message.get("role") in (None, "assistant")
        ]
        return "\n".join(part for part in parts if part.strip()).strip()
    return ""


def looks_serialised(text: str) -> bool:
    """A target that is a dumped object instead of an answer."""
    head = text.lstrip()[:40]
    return head.startswith(("[{", "{'", "[{'")) or "'role':" in text[:200]


def check(plain_row: dict[str, Any], deep_row: dict[str, Any]) -> str | None:
    """None when this deep answer may replace this plain target, else the reason it may not."""
    reference = str(plain_row.get("reference") or "").strip()
    if not reference:
        return "reference-empty"
    window = window_of(plain_row)
    if not deep_fact.fact_in(window, reference):
        return "fact-not-in-plain-window"
    answer = answer_of(deep_row)
    if looks_serialised(answer):
        return "answer-is-serialised-data"
    cited = ids_in(answer)
    if not cited:
        return "answer-without-citation"
    deep_window_ids = ids_in(prompt_of(deep_row))
    if not cited <= deep_window_ids:
        return "deep-cites-outside-its-window"
    if not deep_fact.fact_in(answer, reference):
        return "fact-not-in-deep-answer"
    if not cited <= ids_in(window):
        return "cites-outside-plain-window"
    if opens_with_denial(answer):
        return "answer-opens-with-denial"
    return None


def rank(plain_row: dict[str, Any], deep_row: dict[str, Any]) -> tuple[int, int]:
    """Higher is better: more of the plain window cited, then the same document."""
    cited = ids_in(answer_of(deep_row))
    same_doc = deep_row["meta"].get("document_id") == plain_row["meta"].get("document_id")
    return len(cited & ids_in(window_of(plain_row))), int(same_doc)


def checks_of(row: dict[str, Any]) -> dict[str, bool]:
    """The four checks the hand-built plain rows carry, recomputed for the new target.

    `source_cited` keeps its original meaning - every citation resolves to a fragment the prompt
    contains - because a citation to an absent fragment is the invented-id defect, and the only
    place to catch it after the fact is here.
    """
    text, _ = target_of(row)
    reference = str(row.get("reference") or "")
    window = window_of(row)
    cited = ids_in(text)
    return {
        "ref_in_chunk": bool(reference) and deep_fact.fact_in(window, reference),
        "source_in_window": bool(reference) and deep_fact.fact_in(window, reference),
        "source_cited": bool(cited) and cited <= ids_in(window),
        "fact_in_answer": bool(reference) and deep_fact.fact_in(text, reference),
    }


def repair(plain_row: dict[str, Any], deep_row: dict[str, Any], before: str) -> dict[str, Any]:
    row = json.loads(json.dumps(plain_row))  # deep copy: the source file is never mutated
    text = answer_of(deep_row)
    value = {"text": text, "refused": False}
    # Keep the shape the row arrived in: the merge wrote dicts, older runs wrote `repr(dict)`.
    row["target"] = str(value) if isinstance(plain_row.get("target"), str) else value
    row["meta"] = {
        **row["meta"],
        "variant": "positive",
        "repair": {
            "from": "deep-v2",
            "deep_id": deep_row["meta"].get("id") or deep_row.get("id"),
            "deep_variant": deep_row["meta"].get("variant"),
            "before": "refusal",
            "why": before,
            "reference": str(plain_row.get("reference") or ""),
        },
    }
    row["checks"] = checks_of(row)
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plain_from_deep", description=__doc__.splitlines()[0])
    parser.add_argument("--plain", type=pathlib.Path, required=True)
    parser.add_argument("--deep", type=pathlib.Path, action="append", required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument(
        "--repair-val",
        action="store_true",
        help="also relabel val and test rows (makes earlier stand numbers incomparable)",
    )
    args = parser.parse_args(argv)

    plain = load(args.plain)
    deep = [row for path in args.deep for row in load(path)]
    answers = [row for row in deep if row["meta"].get("variant") == "answer"]
    by_question: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in answers:
        by_question[question_key(str(row["meta"].get("query") or ""))].append(row)

    repairable = REPAIRABLE_SPLITS + (("val", "test") if args.repair_val else ())
    rejects: collections.Counter[str] = collections.Counter()
    skipped_split = 0
    repaired: dict[int, dict[str, Any]] = {}
    for position, row in enumerate(plain):
        refused = target_of(row)[1]
        if not refused:
            continue
        candidates = by_question.get(question_key(str(row.get("question") or "")), [])
        if not candidates:
            rejects["no-deep-answer"] += 1
            continue
        reasons = [(check(row, candidate), candidate) for candidate in candidates]
        passing = [candidate for reason, candidate in reasons if reason is None]
        if not passing:
            rejects[reasons[0][0] or "unknown"] += 1
            continue
        if row["meta"].get("split") not in repairable:
            skipped_split += 1
            continue
        repaired[position] = max(passing, key=lambda candidate: rank(row, candidate))

    # Keyed by position, not by `id`: the plain file has 304 ids shared by two rows, and keying by
    # id wrote one repair over several rows and silently dropped four of them.
    out_rows = [
        repair(row, repaired[position], before="refusal-on-visible-fact")
        if position in repaired
        else row
        for position, row in enumerate(plain)
    ]

    counts = collections.Counter("refusal" if target_of(row)[1] else "positive" for row in out_rows)
    total = sum(counts.values())
    report = {
        "plain": str(args.plain),
        "plain_rows": len(plain),
        "plain_refusals": sum(1 for row in plain if target_of(row)[1]),
        "refusals_with_fact_visible": sum(
            1
            for row in plain
            if target_of(row)[1] and deep_fact.fact_in(window_of(row), row.get("reference") or "")
        ),
        "repaired": len(repaired),
        "repaired_by_split": dict(
            collections.Counter(plain[position]["meta"].get("split") for position in repaired)
        ),
        "repaired_left_alone_in_val_and_test": skipped_split,
        "rejects": dict(rejects),
        "after": {
            "rows": total,
            "positive": counts["positive"],
            "refusal": counts["refusal"],
            "refusal_share": round(counts["refusal"] / total, 4) if total else 0.0,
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
    print(f"строк записано: {len(out_rows)} -> {args.out / 'train.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
