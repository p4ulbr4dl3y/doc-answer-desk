"""Merge a run directory into one dataset file and print what is actually in it.

The run is not the dataset: records arrive from several legs of the same run (a resume, a
repair pass), some positives are bad questions the answerer refused, and 30 questions are
duplicated across editions of the same document. This pass applies every label that can be
recomputed from `windows.jsonl` and writes the merged file.

    uv run python labs/sft_report.py --run <dir> [--out <file.jsonl>]
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import re
from typing import Any

from sft_build import contains, fact_in, split_of

# A refusal sample is any window that does not hold the fact: the teacher's invention still
# produced a legitimate refusal, so `positive-refused` counts here, in one place, forever.
REFUSAL = {"refusal", "positive-refused"}
PUNCT = re.compile(r"[^\wа-яё ]+", re.IGNORECASE)


def load(path: pathlib.Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def question_key(question: str) -> str:
    """Two editions ask the same thing in the same words: the case and the punctuation differ."""
    return PUNCT.sub(" ", question.lower()).strip()


def relabel(records: list[dict[str, Any]], windows: dict[str, dict[str, Any]]) -> None:
    """Recompute the labels the older legs could not write, from the windows they saved."""
    for record in records:
        if record["meta"]["variant"] != "positive" or not record["target"]["refused"]:
            continue
        window = windows.get(record["meta"]["chunk_id"])
        if window is None:
            continue
        in_window = any(contains(hit["text"], record["reference"]) for hit in window["hits"])
        record["meta"]["ref_in_window"] = in_window
        if not in_window:
            record["meta"]["variant"] = "positive-refused"
        record["checks"]["fact_in_answer"] = fact_in(record["target"]["text"], record["reference"])


def apply_adjudication(records: list[dict[str, Any]], labels: list[dict[str, Any]]) -> int:
    """A vote that the window answers is a positive whose target nobody wrote yet."""
    by_chunk = {r["meta"]["chunk_id"]: r for r in records if r["meta"].get("asked")}
    fixed = 0
    for label in labels:
        record = by_chunk.get(label["meta"]["chunk_id"])
        if record is None:
            continue
        if label["meta"]["label"] == "judge-wrong":
            # The model answered from a window the judge had already approved for refusal:
            # the answer is real, so the sample belongs with the positives.
            record["meta"]["variant"] = "positive-substitute"
            record["meta"]["judge_was_wrong"] = True
            record["checks"]["fact_in_answer"] = fact_in(
                record["target"]["text"], record["reference"]
            )
        else:
            # Four cases where the fact is genuinely absent and the model answered anyway.
            # Kept, labelled, and kept out of training until a refusal target exists.
            record["meta"]["variant"] = "fabrication"
        fixed += 1
    return fixed


def sample_class(record: dict[str, Any]) -> str:
    """A question and its refusal are two samples, not a duplicate: the windows differ."""
    name = record["meta"]["variant"]
    if name in ("refusal", "positive-refused"):
        # A refused positive is still a window that does not hold the fact: the teacher
        # invented the question, and the answerer did the right thing with it.
        return "refusal"
    return "positive" if name.startswith("positive") else "hard"


def dedupe(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    dropped = 0
    for record in records:
        key = (question_key(record["question"]), sample_class(record))
        keep = seen.get(key)
        if keep is None:
            seen[key] = record
            continue
        dropped += 1
        # The loser of a duplicate is still a measured answer to the same question from a
        # different window: it becomes an alternative target, never a deleted line.
        keep.setdefault("alternatives", []).append(
            {
                "variant": record["meta"]["variant"],
                "document_id": record["meta"]["document_id"],
                "target": record["target"],
                "checks": record["checks"],
            }
        )
        # Prefer an answered target over a refusal, and a normal positive over a salvaged one.
        better = (not record["target"]["refused"], record["meta"]["variant"] == "positive")
        if better > (not keep["target"]["refused"], keep["meta"]["variant"] == "positive"):
            record.setdefault("alternatives", []).extend(keep["alternatives"])
            seen[key] = record
    return list(seen.values()), dropped


def trim_refusals(records: list[dict[str, Any]], share: float) -> tuple[list[dict[str, Any]], int]:
    """Refusals are cheap to make and expensive to over-train: the mix is chosen, not counted."""
    if share <= 0:
        return records, 0
    positives = [r for r in records if r["meta"]["variant"] not in REFUSAL]
    refusals = [r for r in records if r["meta"]["variant"] in REFUSAL]
    hard = [
        r
        for r in records
        if r["meta"]["variant"] not in REFUSAL and not r["meta"]["variant"].startswith("positive")
    ]
    want = int(len(positives) * share / (1 - share))
    if len(refusals) <= want:
        return records, 0
    # Deterministic order, not random: a dataset that changes every run cannot be compared.
    refusals.sort(
        key=lambda r: hashlib.sha256((r["meta"]["chunk_id"] + r["question"]).encode()).hexdigest()
    )
    return positives + refusals[:want] + hard, len(refusals) - want


def main() -> int:
    parser = argparse.ArgumentParser(prog="sft_report", description=__doc__.splitlines()[0])
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument(
        "--refusal-share",
        type=float,
        default=0.0,
        help="trim refusals to this share of the dataset (0 = keep all)",
    )
    args = parser.parse_args()

    run = pathlib.Path(args.run).expanduser()
    windows = {w["chunk_id"]: w for w in load(run / "windows.jsonl")}
    repaired = load(run / "records.repaired.jsonl")
    labels = [r for r in repaired if "adjudication" in r]
    records = load(run / "records.jsonl") + [r for r in repaired if "repaired" in r]
    relabel(records, windows)
    print(
        f"adjudicated {apply_adjudication(records, labels)} negatives; "
        f"{len([r for r in labels if r['meta']['label'] == 'judge-wrong'])} were the judge's fault"
    )

    trainable = [
        r
        for r in records
        if r["messages"] and r["target"]["text"] and r["meta"]["variant"] != "fabrication"
    ]
    variants = collections.Counter(r["meta"]["variant"] for r in trainable)
    print(f"run {run.name}: {len(records)} records, {len(trainable)} with a target")
    print(f"  variants {dict(variants)}")

    for name in ("positive", "positive-refused"):
        group = [r for r in trainable if r["meta"]["variant"] == name]
        if not group:
            continue
        cited = sum(r["checks"].get("source_cited", False) for r in group)
        fact = sum(r["checks"].get("fact_in_answer", False) for r in group)
        in_chunk = sum(r["checks"].get("ref_in_chunk", False) for r in group)
        print(f"  {name} {len(group)}: cited {cited} fact {fact} in_chunk {in_chunk}")
    asked = [r for r in trainable if r["meta"].get("asked")]
    print(
        f"  negatives {len(asked)}: refused as expected "
        f"{sum(r['checks'].get('refused_as_expected', False) for r in asked)}"
        f"; judge said answerable {sum(1 for r in asked if r['meta'].get('judge_answerable'))}"
    )

    deduped, dropped = dedupe(trainable)
    print(f"  after dedupe {len(deduped)} (dropped {dropped} repeated questions)")
    print(f"  splits {dict(collections.Counter(r['meta']['split'] for r in deduped))}")

    deduped, trimmed = trim_refusals(deduped, args.refusal_share)
    if trimmed:
        share = sum(1 for r in deduped if r["meta"]["variant"] in REFUSAL) / len(deduped)
        print(f"  trimmed {trimmed} refusals to a {share:.0%} share")

    for record in deduped:
        assert record["meta"]["split"] == split_of(record["meta"]["document_id"])
        record["id"] = hashlib.sha256(
            (record["meta"]["chunk_id"] + record["question"]).encode()
        ).hexdigest()[:16]

    if args.out:
        out = pathlib.Path(args.out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as sink:
            for record in deduped:
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"written {len(deduped)} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
