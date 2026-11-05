"""Check a deep-policy dataset row by row, before it costs a GPU session.

The plain lint (`labs/sft_lint.py`) checks one contract: a prompt that asks for a JSON
verdict must have a verdict as its target. A deep row has a different one - a trajectory
cut at a decision point - so the checks here are different:

  * every row carries the tool schema it was trained to call;
  * the one assistant message is either a `search_documents` call with mapping arguments
    or a final text answer - never both empty;
  * a final answer cites at least one chunk id, a refusal cites none: the two ways a deep
    turn can end are both grounded and they never mix;
  * every row of a split sees the same system prompt (a drifting prompt is invisible to the
    trainer);
  * a question never appears in two splits, and one question is not sampled twice at the
    same turn;
  * refusals are a sane share of the set.

    uv run python labs/deep_lint.py DIR [--refusal-share 0.08 0.40]

The refusal band is lower than the plain set's 15% on purpose: deep rows are conditioned on
"the primary already refused", and the model's job there is to search and answer. A refusal
stays honest only when the window truly lacks the fact, so it is the minority outcome by
design - the first partial build came out at 6.9% of final turns, with 244 of 579 finals
holding the fact in the corpus. The floor only guards against a set with almost no refusal
signal left; the ceiling against a set that teaches refusing, and the builder thins towards
its own target when the natural rate is higher. What must stay high is the share of
`refusal-empty` *prompts* (the plan asks for 25% in a batch), because those are where the
refusal/answer decision is learned.
"""

from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

from deep_fact import fact_in

CITATION = re.compile(r"\[([0-9a-f]{16})\]")
TOOL = "search_documents"
SPLITS = ("train", "val")


def rows(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def system_of(row: dict) -> str:
    prompt = row.get("prompt") or []
    return prompt[0].get("content") or "" if prompt and prompt[0].get("role") == "system" else ""


def lint(split: str, row: dict) -> list[str]:
    meta = row.get("meta") or {}
    who = f"{split}/{meta.get('id') or '?'}/{meta.get('turn')}#{meta.get('turn_index')}"
    bad: list[str] = []
    prompt = row.get("prompt") or []
    completion = row.get("completion") or []
    if not prompt or prompt[0].get("role") != "system":
        bad.append(f"{who}: prompt does not open with a system message")
    # The deep trace replays the plain refusal as an assistant message right after the system
    # prompt. Cutting there teaches "refuse with the tool in hand" - 610 such rows were 33% of
    # the first build, and the policy learned exactly that. A target must answer a user or tool.
    if prompt and prompt[-1].get("role") not in {"user", "tool"}:
        bad.append(f"{who}: target does not follow a user or tool message")
    if not row.get("tools"):
        bad.append(f"{who}: no tool schema")
    elif (row["tools"][0].get("function") or {}).get("name") != TOOL:
        bad.append(f"{who}: tool schema is not {TOOL}")
    if len(completion) != 1 or completion[0].get("role") != "assistant":
        bad.append(f"{who}: completion is not exactly one assistant message")
        return bad
    message = completion[0]
    calls = message.get("tool_calls") or []
    text = str(message.get("content") or "").strip()
    if calls:
        for call in calls:
            function = call.get("function") or {}
            if function.get("name") != TOOL:
                bad.append(f"{who}: calls {function.get('name')!r}")
            if not isinstance(function.get("arguments"), dict):
                bad.append(f"{who}: tool arguments are not a mapping")
    if not text and not calls:
        bad.append(f"{who}: empty assistant turn")
    # A final turn must be text: a tool call after the last user message is a cut trajectory.
    if meta.get("turn") == "final":
        if calls:
            bad.append(f"{who}: final turn calls a tool")
        if not text:
            bad.append(f"{who}: final turn has no text")
        cited = bool(CITATION.search(text))
        if meta.get("outcome") == "refusal" and cited:
            bad.append(f"{who}: refusal carries a citation")
        # A refusal is honest only if the fact was not in what the policy was shown.
        # `fact_elsewhere` cannot answer this: it describes the *plain* pass's window, and the
        # deep pass sees the chunks its own searches returned. Two boundaries are deliberate:
        # the system message is excluded (it quotes the recovery block and the answer format, so
        # a reference like "9 - Идентификатор ответа" matched an instruction, not evidence), and
        # references shorter than 40 chars are skipped (a heading fragment is not a fact).
        reference = str(meta.get("reference") or "")
        if meta.get("outcome") == "refusal" and len(reference) >= 40:
            window = "\n".join(
                str(message.get("content") or "")
                for message in prompt
                if message.get("role") != "system"
            )
            if fact_in(window, reference):
                bad.append(f"{who}: refusal with the fact in its own window")
        if meta.get("outcome") == "answer" and not cited:
            bad.append(f"{who}: answer carries no citation")
    elif meta.get("turn") != "tool_call":
        bad.append(f"{who}: turn is {meta.get('turn')!r}")
    if meta.get("turns") and meta.get("turn_number", 0) > meta["turns"]:
        bad.append(f"{who}: turn number past the trace")
    return bad


def main(dir_: str, refusal_share: str = "0.05 0.30", max_report: int = 10) -> int:
    root = Path(dir_).expanduser()
    bad: list[str] = []
    seen: dict[tuple[str, str], str] = {}
    keys: collections.Counter[tuple[str, int]] = collections.Counter()
    total = refused = finals = 0
    share = 0.0
    for split in SPLITS:
        path = root / f"{split}.jsonl"
        if not path.exists() or not rows(path):
            continue
        data = rows(path)
        # The deep system prompt is the base instruction plus a per-trace recovery block
        # (the refusal it replaces, the chunk ids already read). The base part must not
        # drift; the block is why a plain `set()` of prompts says "8 distinct prompts".
        prompts = [system_of(row) for row in data]
        prefix = min(len(text) for text in prompts)
        while prefix and len({text[:prefix] for text in prompts}) > 1:
            prefix -= 1
        if prefix < 200:
            bad.append(f"{split}: system prompt drifts after {prefix} chars")
        for row in data:
            bad.extend(lint(split, row))
            meta = row.get("meta") or {}
            question = str(meta.get("query") or "").strip()
            doc = str(meta.get("id") or "").split(":")[0]
            if question and doc:
                entry = seen.setdefault((doc, question), split)
                if entry != split:
                    bad.append(f"{split}/{meta.get('id')}: question also in {entry}")
            keys[(question, int(meta.get("turn_index") or 0))] += 1
            total += 1
            # The refusal share is over turns that could end in a refusal. Dividing by every
            # row ties the number to how deep the trajectories are - a set with more searches
            # looks more disciplined without a single refusal changing.
            if meta.get("turn") == "final":
                finals += 1
                if meta.get("outcome") == "refusal":
                    refused += 1
    duplicates = [key for key, count in keys.items() if count > 1]
    for question, turn in duplicates[:max_report]:
        bad.append(f"duplicate sample: turn {turn} of {question[:60]!r}")
    share = refused / finals if finals else 0.0
    if finals:
        lo, hi = (float(x) for x in refusal_share.replace(",", " ").split())
        if not lo <= share <= hi:
            bad.append(f"refusal share {share:.1%} outside [{lo:.0%}, {hi:.0%}]")

    print(f"{root}")
    print(f"  rows {total}, finals {finals}, refusals {refused} ({share:.1%} of finals)")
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
        index = argv.index("--refusal-share")
        extra["refusal_share"] = argv[index + 1]
    if "--max-report" in argv:
        index = argv.index("--max-report")
        extra["max_report"] = int(argv[index + 1])
    sys.exit(main(argv[0], **extra))
