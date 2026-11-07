"""What would each recorded turn have earned? Run before any GPU touches the reward.

A reward is a hypothesis about what "better" means, and the cheapest way to falsify it is to
score the traces we already paid for. Two things this catches that no amount of code review
does: a fact the reward calls missing while the answer plainly has it (`fact_in` narrowing on
a paraphrase or a date), and a term that pays for a wrong answer (a citation that repeated the
question's own number).

    python labs/deep_reward_check.py --traces '~/.cache/ocrrag/deep-trace/deep-only-s*.jsonl' \
        --rows ~/.cache/ocrrag/deep-trace/deep-rows.jsonl
"""

from __future__ import annotations

import argparse
import glob
import json
import pathlib
from collections import Counter, defaultdict

from deep_fact import fact_in
from deep_reward import Turn, evidence_ids, is_refusal, score


def normal(text: str) -> str:
    return " ".join((text or "").casefold().split())


def rows_by_id(paths: list[str]) -> dict[str, dict]:
    """Keyed by the question: a trace carries no row id, only the question it answered."""
    table: dict[str, dict] = {}
    for pattern in paths:
        for path in glob.glob(str(pathlib.Path(pattern).expanduser())):
            for line in pathlib.Path(path).read_text().splitlines():
                if line.strip():
                    row = json.loads(line)
                    table[normal(row["query"])] = row
    return table


def turns_of(trace: dict) -> list[tuple[str, str, str]]:
    """(kind, text, observation) in the order the model produced them.

    The kind of the final turn comes from the answerer, not from the text: the model writes
    "во фрагментах нет сведений" as often as it writes the `ОТКАЗ` marker, and a reward that
    only recognises the marker scores a real refusal as a broken answer.
    """
    out: list[tuple[str, str, str]] = []
    refused = bool((trace.get("answer") or {}).get("refused"))
    messages = trace["messages"]
    for index, message in enumerate(messages):
        if message.get("role") != "assistant":
            continue
        text = message.get("content") or ""
        calls = message.get("tool_calls") or []
        if calls:
            after = messages[index + 1].get("content") if index + 1 < len(messages) else ""
            out.append(("tool_call", text, after or ""))
    # The last answer is not in `messages`: that list is what went *into* the model, and the
    # reply that ended the turn lives in `final`. Reading only `messages` scored the answer as
    # an empty string, which looked exactly like a model that cites nothing.
    answer = (trace.get("final") or {}).get("content") or ""
    if answer:
        out.append(("refusal" if refused else "final", answer, ""))
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--traces", nargs="+", required=True)
    parser.add_argument("--rows", nargs="+", required=True)
    parser.add_argument("--examples", type=int, default=6)
    args = parser.parse_args()

    rows = rows_by_id(args.rows)
    traces = [
        json.loads(line)
        for pattern in args.traces
        for path in glob.glob(str(pathlib.Path(pattern).expanduser()))
        for line in pathlib.Path(path).read_text().splitlines()
        if line.strip()
    ]
    # A smoke run writes its own trace and summary beside the real shards, and the summary has
    # no `meta` at all: it is a report, not a trace.
    traces = [trace for trace in traces if "meta" in trace]

    by_kind: dict[str, list[float]] = defaultdict(list)
    by_category: dict[str, list[float]] = defaultdict(list)
    terms = Counter()
    suspicious: list[dict] = []
    scored = 0

    for trace in traces:
        row = rows.get(normal(trace.get("query") or ""))
        if not row:
            continue
        reference = str(row.get("reference") or "")
        category = str(row.get("category") or "")
        answerable = bool(row.get("fact_elsewhere"))
        if not reference:
            continue
        seen: set[str] = set()
        fact_seen = False
        for kind, text, observation in turns_of(trace):
            prior = frozenset(seen)
            seen |= evidence_ids(observation)
            if observation:
                fact_seen = fact_seen or fact_in(observation, reference)
            result = score(
                Turn(kind=kind, text=text, observation=observation, seen_ids=prior),
                reference=reference,
                category=category,
                fact_visible=fact_seen if kind != "tool_call" else False,
                answerable=answerable,
            )
            by_kind[kind].append(result.total)
            by_category[category].append(result.total)
            for name, value in result.terms.items():
                # Count where a term actually paid or cost, not where it exists: a zero is
                # the common case and would make every term look universal.
                if value:
                    terms[name] += 1
            scored += 1
            # An answer that plainly repeats the reference but scores below the fact alone is
            # the failure mode this check exists for: the reward, not the model, is wrong.
            if kind == "final" and fact_in(text, reference) and result.terms.get("fact", 0) <= 0:
                suspicious.append(
                    {
                        "query": trace["query"][:80],
                        "reference": reference[:90],
                        "answer": text[:160],
                        "terms": result.terms,
                    }
                )
            if kind == "final" and is_refusal(text) and fact_seen:
                suspicious.append(
                    {
                        "query": trace["query"][:80],
                        "reference": reference[:90],
                        "answer": "[refusal while the fact was shown] " + text[:120],
                        "terms": result.terms,
                    }
                )

    def summary(values: list[float]) -> dict:
        values = sorted(values)
        return {
            "n": len(values),
            "mean": round(sum(values) / len(values), 3) if values else 0,
            "zero": round(sum(1 for v in values if v == 0) / len(values), 3) if values else 0,
            "max": values[-1] if values else 0,
        }

    print(
        json.dumps(
            {
                "scored_turns": scored,
                "traces": len(traces),
                "by_kind": {k: summary(v) for k, v in by_kind.items()},
                "by_category": {k: summary(v) for k, v in by_category.items()},
                "terms": dict(terms.most_common()),
                "suspicious": suspicious[: args.examples],
                "suspicious_total": len(suspicious),
            },
            ensure_ascii=False,
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
