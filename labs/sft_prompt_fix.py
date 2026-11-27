"""Rewrite the system message of an assembled dataset to the one the answerer actually serves.

Why: `plain-v2.jsonl` holds 1756 rows from two generations of the builder. 1086 of them (62%) carry
a 258-character system message that is only the trailing `JSON_INSTRUCTION` block - "по правилам
выше" pointing at rules that are not there - and 1086 of them have no `meta.system_prompt_sha` at
all. The builder that wrote them computed the system as "" and leaned on the answerer to append the
block. Production does that, so the text mode was almost right by accident; the JSON mode is not,
because the rules being referenced are exactly the rules the model has to follow.

The fix is prompt surgery, not a new teacher run: completions and hit windows are untouched, only
the system message and its provenance are rewritten. `--check` reports how many rows differ and
which shapes they have, so the numbers can be looked at before anything is written.

Usage:
    uv run python labs/sft_prompt_fix.py IN.jsonl OUT.jsonl [--check]
    uv run python labs/sft_prompt_fix.py plain-v2.jsonl plain-v2-fixed.jsonl

Exit codes: 0 written (or nothing to change), 1 the input already cannot be repaired (no system
message, no messages, unparsable line).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

from ocrrag_plugin_answerer_plain.settings import PlainSettings, served_system_prompt

# The prompt forbids "нет сведений" on an answerable row, and it forbids an answer without a
# citation. 5 rows of 1756 break one of those while carrying `variant: positive`, so the target
# teaches that a refusal phrase means `refusal: false` - the exact pairing that leaves a small model
# unable to refuse prose. Nothing is deleted: a quarantined row is written to its own file with a
# reason, and the dataset simply does not contain it.
NO_DATA = re.compile(r"нет сведени|нет данных|не указан|отсутству|не содержится", re.I)

WANT = served_system_prompt(PlainSettings(json_verdict=True))
WANT_SHA = hashlib.sha256(WANT.encode("utf-8")).hexdigest()[:16]


def rewrite(row: dict) -> tuple[dict, bool, str]:
    messages = row.get("messages")
    if not isinstance(messages, list) or not messages:
        return row, False, "no messages"
    before = ""
    replaced = False
    out = []
    for message in messages:
        if message.get("role") == "system":
            before = message.get("content") or ""
            out.append({**message, "content": WANT})
            replaced = True
        else:
            out.append(message)
    if not replaced:
        # A row with no system message is not something to paper over silently: its prompt is a
        # different prompt, and whoever trained on it did not train this instruction.
        out.insert(0, {"role": "system", "content": WANT})
    meta = dict(row.get("meta") or {})
    meta.setdefault("system_prompt_sha_before", meta.get("system_prompt_sha") or "")
    meta["system_prompt_sha"] = WANT_SHA
    return {**row, "messages": out, "meta": meta}, before != WANT, f"{len(before)}->{len(WANT)}"


def contradiction(row: dict) -> str:
    """Why this row cannot teach what the prompt asks, or "" if it can.

    Reads the assembled record, not the export: the gold answer is `target.text` and the label is
    `meta.variant`. A `positive` row whose text says "нет сведений" teaches the model that a no-data
    phrase means "answerable" - the opposite of the prompt, and the likely reason a small adapter
    refuses prose far worse than tables.
    """
    meta = row.get("meta") or {}
    target = row.get("target") or {}
    text = str(target.get("text") or "")
    if not text:
        return ""
    label = str(meta.get("variant") or "")
    # `positive-refused` is a deliberate variant: the reference refused, the answer does not have
    # to. Only the plain `positive` label claims "this answer is complete and citable".
    if label == "positive" and NO_DATA.search(text):
        return "positive_with_no_data_phrase"
    if label == "positive" and "[" not in text:
        return "positive_without_citation"
    return ""


def main(
    src: str, dst: str | None = None, check: bool = False, quarantine: str | None = None
) -> int:
    path = Path(src).expanduser()
    shapes: dict[int, int] = {}
    changed = total = 0
    failures: list[str] = []
    rows: list[dict] = []
    rejected: list[dict] = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            failures.append(f"line {n}: {exc}")
            continue
        total += 1
        fixed, differs, _ = rewrite(row)
        why_bad = contradiction(fixed)
        if why_bad and quarantine:
            rejected.append({**fixed, "rejected": why_bad})
            continue
        size = len(fixed["messages"][0].get("content") or "")
        shapes[size] = shapes.get(size, 0) + 1
        changed += int(differs)
        rows.append(fixed)
    print(f"{path}")
    print(
        f"  rows {total}, would rewrite {changed}, target system {len(WANT)} chars sha {WANT_SHA}"
    )
    if rejected:
        print(f"  quarantined {len(rejected)}: {sorted({r['rejected'] for r in rejected})}")
    for size, count in sorted(shapes.items()):
        print(f"  result shape {size} chars: {count}")
    for line in failures[:10]:
        print(f"  FAIL {line}")
    if check or failures:
        return 1 if failures else 0
    assert dst, "OUT.jsonl is required unless --check"
    out = Path(dst).expanduser()
    tmp = out.with_suffix(out.suffix + ".tmp")
    with tmp.open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, out)  # atomic: a half-written dataset is worse than a failed run
    print(f"  wrote {out} ({len(rows)} rows)")
    if quarantine and rejected:
        q = Path(quarantine).expanduser()
        q.parent.mkdir(parents=True, exist_ok=True)
        with q.open("a") as fh:
            for row in rejected:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        print(f"  wrote {q} ({len(rejected)} rows, kept, not deleted)")
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    plain = [a for a in argv if not a.startswith("--")]
    q = argv[argv.index("--quarantine") + 1] if "--quarantine" in argv else None
    sys.exit(main(plain[0], plain[1] if len(plain) > 1 else None, "--check" in argv, q))
