"""Build the deep-policy SFT dataset from recorded answerer traces.

The deep policy learns one thing: what to do after the primary answerer refused. So the
rows are traces of the `agent` answerer, not reconstructions of them - `trace_path` in the
plugin wrote every message the model saw and every turn it produced.

A trace is not one sample, it is a trajectory: a tool call, the fragments it got back, the
next decision, the final answer. The student has to learn the whole policy, so every
assistant turn becomes its own sample - the tool-call turns teach *what to search*, the
final turn teaches *when to stop and how to answer or refuse*. A single completion per
trace would teach the answer and hide the search.

The filters are the ones the plain set learned the hard way:

* a turn cut by its own wall clock (`deadline: hit`) or by `max_steps` teaches a policy the
  deployment cannot run, so the trace is dropped;
* a citation the model never saw is an invented id: dropped, not fixed;
* a refusal is honest only if the fact was not in the fragments the model read. The deep
  pass exists to look further before giving up, so refusing where the fact was shown is
  exactly the primary's mistake repeated deeper - the v6 lesson;
* refusals are thinned to a fixed share by a hash of the trace id, not by shuffling: the
  share is stable across rebuilds and a question never moves from refusal to answer.

    .venv/bin/python labs/deep_sft.py \\
        --traces ~/.cache/ocrrag/deep-trace/deep-only-*.jsonl \\
        --rows ~/.cache/ocrrag/deep-trace/deep-rows.jsonl \\
        --out ~/.cache/ocrrag/sft/dataset/deep-v1
"""

from __future__ import annotations

import argparse
import collections
import glob
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from deep_fact import fact_in

CITATION = re.compile(r"\[([0-9a-f]{16})\]")

# The deep window the rollout environment serves (`deep_env_server.py --spec`). A trace whose
# own `limits` disagree came from another run and cannot be replayed against this server.
SERVED_SEARCH_K = 6
# The deep pass serves on the same non-reasoning LFM3 as the primary: teaching thoughts we
# never send is teaching a model we do not run (same rule as `labs/lfm3_export.py`).
TEMPLATE_KWARGS = {"enable_thinking": False}
SPLITS = ("train", "val", "test")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def normal(query: str) -> str:
    return " ".join(query.casefold().split())


def as_bool(value: object) -> bool:
    """`'False'` is a truthy string, and a rows file written before the fix carries it.

    An inverted `fact_elsewhere` does not fail a gate - it silently moves every question into
    the "the corpus holds the fact" group, so the eval measures the wrong half of the set.
    """
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def trace_attrs(trace: dict[str, Any]) -> dict[str, str]:
    answer = trace.get("answer") or {}
    return {str(key): str(value) for key, value in (answer.get("attrs") or {}).items()}


def is_refusal(trace: dict[str, Any]) -> bool:
    """The typed flag decides; the marker is only checked for agreement."""
    answer = trace.get("answer") or {}
    if answer.get("refused") is not None:
        return bool(answer["refused"])
    return (trace.get("final") or {}).get("content", "").lstrip().upper().startswith("ОТКАЗ")


def tool_calls(trace: dict[str, Any]) -> int:
    total = 0
    for message in trace.get("messages") or ():
        total += len(message.get("tool_calls") or ())
    return total


def wire_tool_calls(message: dict[str, Any]) -> dict[str, Any]:
    """The OpenAI wire form keeps `arguments` as JSON text; the chat template wants a mapping.

    LFM3's template raises on a string - "parse arguments with json.loads() before applying
    the chat template" - and the server does that parsing for us, so the trace (which is
    wire format, what the model *produced*) has to be converted back to a mapping or every
    sample with a tool call fails to render.
    """
    calls = message.get("tool_calls")
    if not calls:
        return message
    parsed = []
    for call in calls:
        function = dict(call.get("function") or {})
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                function["arguments"] = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError:
                function["arguments"] = {}
        parsed.append({**call, "function": function})
    return {**message, "tool_calls": parsed}


def trajectory(trace: dict[str, Any]) -> list[dict[str, Any]]:
    """The whole turn: every message the model saw, plus the reply it produced last.

    `messages` holds the messages of the *last* request, so the final reply is not in it -
    the plugin keeps it in `final`. A trace of an older build may already carry it twice;
    the duplicate is what the model produced, not something it saw, so it is removed.
    """
    messages = [dict(message) for message in trace.get("messages") or ()]
    text = str((trace.get("final") or {}).get("content") or "").strip()
    if not text:
        return messages
    last = messages[-1] if messages else None
    if (
        last is not None
        and last.get("role") == "assistant"
        and not last.get("tool_calls")
        and str(last.get("content") or "").strip() == text
    ):
        return messages
    return [*messages, {"role": "assistant", "content": text}]


def shown_text(trace: dict[str, Any]) -> str:
    """Everything the model read in this turn: the prior window and every tool result."""
    parts = []
    for message in trace.get("messages") or ():
        if message.get("role") in ("user", "tool"):
            content = message.get("content")
            if content:
                parts.append(str(content))
    return "\n\n".join(parts)


def judge(trace: dict[str, Any], source: dict[str, Any] | None) -> tuple[bool, str]:
    """One reason per rejection: the report must say what the traces cost and why."""
    limits = trace.get("limits") or {}
    # A trace collected under another window teaches a shape the rollout environment will
    # never serve: the model learns to read eight fragments while `search_k` hands it six.
    # The collection rewrites its spec per shard, so old shards survive an rsync and land
    # here beside the new ones; the window is the one knob that must match the server.
    if int(limits.get("search_k") or SERVED_SEARCH_K) != SERVED_SEARCH_K:
        return False, "config_drift"
    text = str((trace.get("final") or {}).get("content") or "").strip()
    if not text:
        return False, "empty"
    attrs = trace_attrs(trace)
    if attrs.get("deadline") == "hit":
        return False, "deadline"
    if attrs.get("citations") == "unknown":
        return False, "unknown_citation"
    seen = set(trace.get("seen_chunk_ids") or ())
    answer = trace.get("answer") or {}
    cited = set(answer.get("citations") or ())
    if not cited <= seen:
        return False, "citation_not_seen"
    if not set(CITATION.findall(text)) <= seen:
        return False, "marker_not_seen"
    searches = int(attrs.get("searches") or tool_calls(trace))
    if is_refusal(trace):
        if not searches:
            return False, "refusal_without_search"
        # A refusal that carries a `[chunk]` marker is read downstream as an answer with a
        # citation attached to it: the marker is resolved into `Answer.citations`, and the UI
        # then shows evidence under "во фрагментах нет данных". The plain set holds the same
        # line - a refusal cites nothing - and one row out of 124 is not worth the ambiguity.
        if CITATION.search(text):
            return False, "refusal_with_citation"
        reference = str((source or {}).get("reference") or "")
        # The gate is over what the model actually read, not over the corpus: a refusal is
        # honest when the fact was not in the window, and harmful when it was.
        if reference and fact_in(shown_text(trace), reference):
            return False, "refusal_where_fact_was_shown"
        return True, "refusal"
    if not cited:
        return False, "answer_without_citation"
    return True, "answer"


def turn_samples(
    trace: dict[str, Any],
    source: dict[str, Any] | None,
    reason: str,
    tools: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """One sample per assistant turn that answers a user or tool message.

    The replayed plain refusal in front of the trace is history, not a decision point.
    """
    turns = trajectory(trace)
    attrs = trace_attrs(trace)
    meta = trace.get("meta") or {}
    answer = trace.get("answer") or {}
    reference = str((source or {}).get("reference") or "")
    samples: list[dict[str, Any]] = []
    number = 0
    for index, message in enumerate(turns):
        if message.get("role") != "assistant":
            continue
        number += 1
        prompt = turns[:index]
        if not prompt or prompt[0].get("role") != "system":
            continue
        # A target is the policy's own move, never the history it was handed. Every deep trace
        # replays the plain pass's refusal as an assistant message right after the system
        # prompt, and cutting there produced 610 rows - a third of the set - teaching "refuse
        # although the fragments and the tool are right here": the p130 probe then refused 32
        # of 36 samples, including prompts whose teacher searched. A cut is legitimate only
        # after a user or tool message, so the replayed refusal stays context.
        if prompt[-1].get("role") not in {"user", "tool"}:
            continue
        completion = message
        is_final = index == len(turns) - 1
        samples.append(
            {
                "prompt": [wire_tool_calls(dict(item)) for item in prompt],
                "completion": [wire_tool_calls(dict(completion))],
                "chat_template_kwargs": dict(TEMPLATE_KWARGS),
                "tools": tools,
                "meta": {
                    "id": (source or {}).get("id", ""),
                    "query": trace.get("query", ""),
                    "split": (source or {}).get("split") or "train",
                    "variant": (source or {}).get("variant", ""),
                    "category": (source or {}).get("category", ""),
                    "fact_elsewhere": as_bool((source or {}).get("fact_elsewhere")),
                    # The reward reads this to decide whether a turn found the fact, and the
                    # refusal gate needs it to tell "declined with the answer in the window"
                    # from "declined honestly". Without it here, a GRPO run would have to join
                    # the row file back in at reward time - a second source of truth for the
                    # same string.
                    "reference": reference,
                    "outcome": reason,
                    "turn": "final" if is_final else "tool_call",
                    "turn_index": index,
                    "turn_number": number,
                    "turns": sum(1 for item in turns if item.get("role") == "assistant"),
                    "tool_calls": tool_calls(trace),
                    "searches": int(attrs.get("searches") or 0),
                    "citations": len(answer.get("citations") or ()),
                    "fact_in_answer": fact_in(str(answer.get("text") or ""), reference)
                    if reference and not is_refusal(trace)
                    else False,
                    "model": str(trace.get("model") or ""),
                    "spec_sha256": str(meta.get("spec_sha256") or ""),
                    "namespace": str(meta.get("namespace") or ""),
                    "shard": meta.get("shard"),
                    "ts": trace.get("ts"),
                },
            }
        )
    return samples


def hash_key(sample: dict[str, Any]) -> str:
    """Stable, split-independent key for the refusal share.

    The key is the question plus the turn index: the same question thins out the same way
    on every rebuild, and the tool-call and final turns of one trace are decided together
    only if they share the hash - they do not have to, a refusal trace is kept whole below.
    """
    meta = sample["meta"]
    return f"{meta.get('query', '')}|{meta.get('turn_index')}"


def thin_refusals(samples: list[dict[str, Any]], share: float) -> tuple[list[dict[str, Any]], int]:
    """Keep whole refusal traces until they reach `share` of the set.

    Refusals are a minority of the deployed traffic and a majority of this set: every
    question here is one the primary already refused. Training on all of them teaches
    refusing. The choice is by a hash, so it is reproducible and a question never flips
    between runs; the trace is kept or dropped whole, because half a trajectory teaches a
    policy that searches and then forgets it searched.
    """
    if share >= 1.0:
        return samples, 0
    answers = [row for row in samples if row["meta"]["outcome"] != "refusal"]
    refusals = [row for row in samples if row["meta"]["outcome"] == "refusal"]
    if share <= 0.0:
        return answers, len(refusals)
    # A trace is a group: the same question, the same turn count.
    groups: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in refusals:
        meta = row["meta"]
        groups[f"{meta.get('query', '')}|{meta.get('ts')}"].append(row)
    wanted = int(share * len(answers) / max(1e-9, 1 - share))
    ordered = sorted(
        groups.values(),
        key=lambda group: hashlib.sha256(group[0]["meta"]["query"].encode()).hexdigest(),
    )
    kept: list[dict[str, Any]] = []
    for group in ordered:
        if len(kept) >= wanted:
            break
        kept.extend(group)
    dropped = sum(len(group) for group in ordered) - len(kept)
    return [*answers, *kept], dropped


def build(args: argparse.Namespace) -> int:
    from ocrrag_plugin_answerer_agent.tools import search_tool

    sources: dict[str, dict[str, Any]] = {}
    for path in (Path(p).expanduser() for p in args.rows):
        for row in read_jsonl(path):
            query = str(row.get("query") or "").strip()
            if query:
                sources[normal(query)] = row

    traces: dict[str, dict[str, Any]] = {}
    for path in (Path(p).expanduser() for p in args.traces):
        for trace in read_jsonl(path):
            query = str(trace.get("query") or "").strip()
            if not query:
                continue
            key = normal(query)
            previous = traces.get(key)
            # A rerun with a better outcome wins: an answered trace is the one worth keeping.
            if previous is None or (not is_refusal(trace) and is_refusal(previous)):
                traces[key] = trace

    kept: list[dict[str, Any]] = []
    rejected: collections.Counter[str] = collections.Counter()
    for key, trace in traces.items():
        source = sources.get(key)
        ok, reason = judge(trace, source)
        if not ok:
            rejected[reason] += 1
            continue
        limits = trace.get("limits") or {}
        search_k = int(limits.get("search_k") or 6)
        kept.extend(turn_samples(trace, source, reason, [search_tool(max_k=search_k)]))

    kept, thinned = thin_refusals(kept, args.refusal_share)
    kept.sort(key=lambda row: hashlib.sha256(hash_key(row).encode()).hexdigest())

    by_split: dict[str, list[dict[str, Any]]] = {split: [] for split in SPLITS}
    for row in kept:
        split = str(row["meta"]["split"] or "train")
        by_split.setdefault(split, []).append(row)

    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "traces": len(traces),
        "samples": len(kept),
        "rejected_traces": dict(rejected),
        "refusals_thinned": thinned,
        "splits": {split: len(rows) for split, rows in by_split.items() if rows},
        "outcomes": dict(collections.Counter(row["meta"]["outcome"] for row in kept)),
        "turns": dict(collections.Counter(row["meta"]["turn"] for row in kept)),
        "fact_in_answer": dict(
            collections.Counter(
                str(row["meta"]["fact_in_answer"])
                for row in kept
                if row["meta"]["outcome"] == "answer" and row["meta"]["turn"] == "final"
            )
        ),
        "by_category": {},
        "provenance": sorted(
            {
                (row["meta"]["spec_sha256"], row["meta"]["namespace"], row["meta"]["shard"])
                for row in kept
            }
        ),
    }
    categories: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    for row in kept:
        categories[str(row["meta"]["category"] or "unknown")][row["meta"]["outcome"]] += 1
    report["by_category"] = {key: dict(value) for key, value in sorted(categories.items())}

    for split, rows in by_split.items():
        if not rows:
            continue
        target = out / f"{split}.jsonl"
        with target.open("w", encoding="utf-8") as sink:
            for row in rows:
                sink.write(json.dumps(row, ensure_ascii=False) + "\n")
        report.setdefault("files", {})[split] = str(target)
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="deep_sft", description=__doc__.splitlines()[0])
    root.add_argument("--traces", action="append", required=True, help="trace JSONL (globs ok)")
    root.add_argument("--rows", action="append", default=[], help="source rows with split/meta")
    root.add_argument("--out", required=True)
    root.add_argument(
        "--refusal-share",
        type=float,
        default=0.25,
        help="target share of refusal traces among the kept samples (1.0 keeps all)",
    )
    return root


def expand(patterns: list[str]) -> list[str]:
    paths: list[str] = []
    for pattern in patterns:
        matches = sorted(glob.glob(str(Path(pattern).expanduser())))
        paths.extend(matches or [str(Path(pattern).expanduser())])
    return paths


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    args.traces = expand(args.traces)
    args.rows = expand(args.rows)
    return build(args)


if __name__ == "__main__":
    raise SystemExit(main())
