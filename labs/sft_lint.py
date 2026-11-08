"""Check a dataset directory before it is trained on, row by row.

Why this exists: v4 was trained for 78 minutes on 1523 rows whose prompt demanded
`{"answer", "refusal"}` and whose completion was prose. Every check I ran before that launch
passed - window fits, tokens fit, shuffle seed set, prompts byte-identical to the previous export -
because I checked the half of the row I had just changed. The invariant that mattered, "the target
has the shape the prompt asks for", was inherited from an older run and never re-asserted, and the
disagreement was even recorded in the data (`meta.target_json: false`) where nobody read it.

So the checks here are not about this export or that one. They are the assertions I am tempted to
skip when reusing an artifact:

  * the completion has the shape the prompt demands (JSON verdict vs free prose);
  * a refusal carries no citation, an answer carries at least one;
  * every row of a split sees the same system prompt (a prompt that drifts across rows is a bug
    the trainer cannot see);
  * refusals are a sane share of the set;
  * the reference for the verdict is in `meta.variant`, not parsed out of prose;
  * no test prompt leaks into train (split by document, never by question);
  * nothing is empty, nothing is unparsable.

Usage:
    uv run python labs/sft_lint.py DIR [--refusal-share 0.25 0.40] [--max-report 10]

Exit codes: 0 clean, 1 violations found. Every violation is printed with its row id - a lint that
says "something is wrong" costs as much as no lint.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from lfm3_export import want_json_verdict

CITE = "["


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def system_of(row: dict) -> str:
    for m in row.get("prompt") or []:
        if m.get("role") == "system":
            return m.get("content") or ""
    return ""


def verdict(text: str) -> dict | None:
    text = text.strip()
    if not (text.startswith("{") and text.endswith("}")):
        return None
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def lint(split: str, row: dict, want_json: bool) -> list[str]:
    """Everything wrong with one row, in the row's own words."""
    bad: list[str] = []
    who = (row.get("meta") or {}).get("id") or "?"
    completion = "".join(
        (m.get("content") or "") for m in (row.get("completion") or []) if isinstance(m, dict)
    )
    if not completion.strip():
        return [f"{split}/{who}: empty completion"]
    value = verdict(completion)
    if want_json and value is None:
        # The v4 bug, in one line: a prompt asking for a verdict and a target that is not one.
        return [
            f"{split}/{who}: prompt asks for JSON verdict, completion is prose: {completion[:60]!r}"
        ]
    if want_json and value is not None:
        if set(value) != {"answer", "refusal"}:
            bad.append(f"{split}/{who}: keys {sorted(value)} != ['answer', 'refusal']")
        elif not isinstance(value["refusal"], bool):
            bad.append(f"{split}/{who}: refusal is {type(value['refusal']).__name__}, not bool")
        elif not str(value["answer"]).strip():
            bad.append(f"{split}/{who}: refusal={value['refusal']} with an empty answer")
        elif value["refusal"] and CITE in str(value["answer"]):
            bad.append(f"{split}/{who}: refusal carries a citation")
        elif not value["refusal"] and CITE not in str(value["answer"]):
            bad.append(f"{split}/{who}: answer carries no citation")
    elif not want_json and CITE not in completion:
        bad.append(f"{split}/{who}: answer carries no citation")

    # The refusal label must come from the data, not from parsing the prose. v3's report parsed it,
    # found nothing, and silently counted 45 refusal rows as answerable.
    label = (row.get("meta") or {}).get("variant")
    if label is None:
        bad.append(f"{split}/{who}: meta.variant missing - the verdict has no label")
    elif want_json and value is not None:
        refused_by_target = value.get("refusal") is True
        refused_by_label = str(label).startswith("refusal")
        if refused_by_target != refused_by_label:
            bad.append(f"{split}/{who}: variant={label} but target refusal={refused_by_target}")
    return bad


def main(dir_: str, refusal_share: str = "0.25 0.40", max_report: int = 10) -> int:
    root = Path(dir_).expanduser()
    bad: list[str] = []
    seen: dict[str, str] = {}
    total = refused = 0
    for split in ("train", "val", "test"):
        path = root / f"{split}.jsonl"
        if not path.exists():
            bad.append(f"missing split: {path}")
            continue
        data = rows(path)
        if not data:
            bad.append(f"empty split: {path}")
            continue
        if data[0].get("completion") is None:
            # This lint reads `prompt`/`completion` with a JSON verdict. `plain-v9` delivers
            # `messages`/`target`, so every check below would fire on a missing key and bury the
            # real verdict in thousands of "empty completion" lines. A lint that cannot read the
            # shape says so - `labs/plain_set_audit.py` is the reader for this one.
            print(f"{path.name}: форма messages/target, не prompt/completion")
            print("  читает labs/plain_set_audit.py --dir <набор>")
            return 2
        # One system prompt per split: a prompt that drifts between rows trains the model on a
        # different instruction than the one served, which is the oldest bug in this project.
        shas = {hash(system_of(r)) for r in data}
        if len(shas) != 1:
            bad.append(f"{split}: {len(shas)} distinct system prompts in one split")
        want_json = want_json_verdict(system_of(data[0]))
        for row in data:
            bad.extend(lint(split, row, want_json))
            meta = row.get("meta") or {}
            doc = meta.get("document_id") or ""
            question = row.get("prompt", [{}, {}])[-1].get("content", "")
            # `plain-v9` carries `messages`/`target`, not `prompt`/`completion`: a shape this lint
            # does not know produced an IndexError on an empty string instead of a verdict, and a
            # lint that dies is read as a lint that passed.
            lines = question.splitlines() if isinstance(question, str) else []
            first = lines[0][:120] if lines else ""
            if doc and first:
                key = f"{doc}::{first}"
                if key in seen and seen[key] != split:
                    bad.append(f"{split}/{meta.get('id')}: prompt also in {seen[key]}")
                seen.setdefault(key, split)
            completion = "".join(m.get("content") or "" for m in row.get("completion") or [])
            total += 1
            value = verdict(completion)
            refused_target = (value or {}).get("refusal") is True
            if refused_target or str(meta.get("variant")).startswith("refusal"):
                refused += 1
    lo, hi = (float(x) for x in refusal_share.replace(",", " ").split())
    share = refused / total if total else 0.0
    if not lo <= share <= hi:
        bad.append(f"refusal share {share:.1%} outside [{lo:.0%}, {hi:.0%}]")

    print(f"{root}")
    print(f"  rows {total}, refusals {refused} ({share:.1%})")
    if bad:
        for line in bad[:max_report]:
            print(f"  FAIL {line}")
        if len(bad) > max_report:
            print(f"  ... and {len(bad) - max_report} more")
        print(f"  {len(bad)} violations")
        return 1
    print("  clean")
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    extra: dict = {}
    if "--refusal-share" in argv:
        i = argv.index("--refusal-share")
        extra["refusal_share"] = argv[i + 1]
    if "--max-report" in argv:
        i = argv.index("--max-report")
        extra["max_report"] = int(argv[i + 1])
    sys.exit(main(argv[0], **extra))
