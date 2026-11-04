"""Build the sufficiency judge's training data out of labels we already have.

The judge answers one question: do these fragments contain the answer to this question? That is not
a new annotation - the SFT dataset already says so, row by row, in `meta.variant`: `positive` means
the teacher answered from these fragments, `refusal` means the fragments held nothing. 1519 train
rows and 109 test rows come free.

The input is deliberately **not** the model's answer. Measured: a linear judge on the answer text
scores AUC 0.672 and finds the same 17 of 45 refusals the model itself finds, because on the 28
missed rows the model invented a confident answer that reads like every other answer. The error is
invisible in the prose; it is only visible in the evidence, so the evidence is what the judge sees.

Every fragment is kept but truncated at the head, not dropped: the eight fragments the retriever
served are the whole input the model will get, and a row whose answer sits in the eighth fragment
must not look like a row with no answer at all. Truncating one fragment's tail costs a little
recall; dropping the fragment invents a refusal.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from prompt_parts import split_hits


def render(question: str, fragments: list[str], per_fragment_chars: int) -> str:
    parts = [f"Вопрос: {question}"]
    for index, fragment in enumerate(fragments, 1):
        parts.append(f"Фрагмент {index}:\n{fragment[:per_fragment_chars]}")
    return "\n\n".join(parts)


def render_pair(question: str, fragment: str) -> str:
    """One fragment against the question: the shape the base reranker was pretrained on.

    The eight-fragment concatenation is a shape it has never seen, and it cost 0.539 on the test
    split against 0.707 for the same base with its sign flipped. A reranker is trained to compare a
    query with one passage; giving it the pairs it expects is not a refinement, it is the premise.
    """
    return f"Вопрос: {question}\n\nФрагмент: {fragment}"


def build_pairs(split_dir: Path, out_dir: Path, per_fragment_chars: int) -> dict[str, int]:
    """Rows of one fragment each, grouped by the row they came from.

    The label stays the row's label: the dataset says "the teacher could not answer from these
    fragments", not which of the eight held the answer. That makes a pair label noisy for positives,
    which is exactly why the decision is taken over the group's scores and not per pair.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for split in ("train", "val", "test"):
        source = split_dir / f"{split}.jsonl"
        if not source.exists():
            continue
        sink = out_dir / f"{split}.jsonl"
        written = 0
        with sink.open("w", encoding="utf-8") as handle:
            for line in source.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                meta = row["meta"]
                question, fragments = split_hits(row["prompt"])
                if not fragments:
                    continue
                for index, fragment in enumerate(fragments, 1):
                    handle.write(
                        json.dumps(
                            {
                                # `id` alone is not unique: one question carries both a positive
                                # and a refusal row, and collapsing them would put the same fragment
                                # under two labels. The dataset's own dedup key is `id:variant`.
                                "group": f"{meta['id']}:{meta['variant']}",
                                "index": index,
                                "of": len(fragments),
                                "variant": meta["variant"],
                                "document_id": meta["document_id"],
                                "kind": meta["kind"],
                                "label": int(meta["variant"] == "refusal"),
                                # Both halves kept apart as well as joined: a dual-encoder head sees
                                # two vectors, and parsing the joined text back into halves would be
                                # the third copy of the markup regex.
                                "question": question,
                                "fragment": fragment[:per_fragment_chars],
                                "text": render_pair(question, fragment[:per_fragment_chars]),
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    written += 1
        counts[split] = written
    return counts


def build(split_dir: Path, out_dir: Path, per_fragment_chars: int) -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for split in ("train", "val", "test"):
        source = split_dir / f"{split}.jsonl"
        if not source.exists():
            continue
        sink = out_dir / f"{split}.jsonl"
        written = 0
        with sink.open("w", encoding="utf-8") as handle:
            for line in source.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                meta = row["meta"]
                question, fragments = split_hits(row["prompt"])
                if not fragments:
                    continue
                handle.write(
                    json.dumps(
                        {
                            "id": meta["id"],
                            "variant": meta["variant"],
                            "document_id": meta["document_id"],
                            "kind": meta["kind"],
                            # 1 = the fragments do not answer the question, i.e. the served answer
                            # must be a refusal. The judge's only job.
                            "label": int(meta["variant"] == "refusal"),
                            "text": render(question, fragments, per_fragment_chars),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                written += 1
        counts[split] = written
    return counts


def main() -> int:
    source = Path(sys.argv[1]).expanduser()
    out = Path(sys.argv[2]).expanduser()
    per_fragment = int(sys.argv[3]) if len(sys.argv) > 3 else 700
    if "--pairs" in sys.argv:
        counts = build_pairs(source, out, per_fragment)
        for split, count in counts.items():
            rows = [json.loads(line) for line in (out / f"{split}.jsonl").read_text().splitlines()]
            groups = {row["group"] for row in rows}
            print(f"{split}: {count} pairs in {groups and len(groups)} groups")
        print(out)
        return 0
    counts = build(source, out, per_fragment)
    for split, count in counts.items():
        rows = [json.loads(line) for line in (out / f"{split}.jsonl").read_text().splitlines()]
        refusals = sum(row["label"] for row in rows)
        widths = sorted(len(row["text"]) for row in rows)
        print(
            f"{split}: {count} rows, {refusals} refusals ({refusals / max(count, 1):.0%}), "
            f"chars p50 {widths[len(widths) // 2]} max {widths[-1]}"
        )
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
