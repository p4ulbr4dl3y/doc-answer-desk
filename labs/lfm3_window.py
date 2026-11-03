"""Shrink a dataset window to a character budget, keeping the row's own evidence.

Why: LFM3 pays for prefill at 212 tok/s on a CPU-only box (659 on Metal), so the served window is a
quality/latency dial, not a constant. To find the knee we cut the fragment list down and re-ask the
same questions, but a cut can drop the fragment that holds the answer - so every row records
`evidence_kept`, and a row whose supporting fragment did not survive must not be scored as a wrong
answer. The supporting fragment is the one the target answer cites - `meta.id` is the corpus chunk the
question was written from, not necessarily the fragment the prompt shows.

    uv run python labs/lfm3_window.py --rows test.jsonl --budget-chars 6000 --out w6k.jsonl
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re

FRAGMENT = re.compile(r"^\[[0-9a-f]{16}\] document=", re.MULTILINE)
HEADER = "Уже найденные фрагменты:\n"


def shrink(content: str, budget: int) -> tuple[str, list[str]]:
    """Keep whole fragments, in order, until the next one would exceed the budget."""
    head, _, body = content.partition(HEADER)
    starts = [m.start() for m in FRAGMENT.finditer(body)]
    if not starts:
        return content, []
    kept: list[str] = []
    for i, start in enumerate(starts):
        stop = starts[i + 1] if i + 1 < len(starts) else len(body)
        if len(body[:stop]) > budget and kept:
            break
        kept.append(body[start:stop])
    ids = [m.group(0)[1:17] for m in FRAGMENT.finditer("\n".join(kept))] if kept else []
    return head + HEADER + "".join(kept), ids


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--budget-chars", type=int, required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    total = kept_n = 0
    with out.open("w", encoding="utf-8") as fh:
        for line in pathlib.Path(args.rows).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            total += 1
            msg = row["prompt"][1]
            msg["content"], kept_ids = shrink(msg["content"], args.budget_chars)
            target = row["completion"][0]["content"]
            cited = re.findall(r"\[([0-9a-f]{16})\]", target)
            # A refusal has nothing to keep: its fragment must stay irrelevant, whatever the budget.
            row["meta"]["evidence_kept"] = not cited or all(c in kept_ids for c in cited)
            row["meta"]["window_chars"] = len(msg["content"])
            kept_n += bool(row["meta"]["evidence_kept"])
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{out}: {total} rows, evidence kept in {kept_n}, budget {args.budget_chars} chars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
