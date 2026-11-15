"""The same traces, cut for a searcher: search until the window covers the fact, then hand over.

The deep traces already contain the decision the hybrid needs, only labelled for the wrong job.
An assistant turn either calls `search_documents` - and the truth at that moment was "the fact is
not in the window yet" - or it writes the final answer, and the truth there was "the window is
good enough". For an answerer those are answer and refusal; for a searcher the second one is a
*stop*, and the answer text is not the target at all.

So this builder does not relabel, it re-cuts. For each trace it walks the states in order, finds
the first state whose window carries the fact (`source_chunk_id` of the question, or the reference
sentence as a fallback), and:

* every state before it keeps the trace's own `search_documents` call - the model searched there
  and searching was right;
* that state becomes `finish_search(found=true)` - the window is good, hand it over;
* traces that never got there end with `finish_search(found=false)` on the last state;
* states after the first covered one are not emitted. They are the over-search the current traces
  show (2.1 calls where one sufficed), and a dataset that keeps them teaches more of it.

Prompts are re-rendered, not copied: the deployed system prompt tells the model how to answer and
cite, which is exactly what a searcher must not do. The recovery block is rebuilt in searcher
words from this question's own prior ids and queries.

    .venv/bin/python labs/deep_search_rows.py build \
        --out ~/.cache/ocrrag/sft/dataset/deep-search-v1 \
        --traces '~/.cache/ocrrag/deep-trace/deep-only-s*.jsonl' \
        --traces '~/.cache/ocrrag/deep-trace/deep-replay-mac.jsonl'
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import deep_v2_rows as v2
import sft_build
from ocrrag_plugin_answerer_agent.answerer import FORCED_FINAL_PROMPT
from ocrrag_plugin_answerer_agent.settings import (
    SEARCHER_RECOVERY_PROMPT,
    SEARCHER_SYSTEM_PROMPT,
)
from ocrrag_plugin_answerer_agent.tools import (
    FINISH_TOOL_NAME,
    MAX_QUERIES,
    SEARCH_TOOL_NAME,
    finish_tool,
    search_tool,
)


def norm(text: str) -> str:
    return v2.norm(text)


def prompt_text(messages: list[dict[str, Any]]) -> str:
    return "\n".join(str(message.get("content") or "") for message in messages)


def tool_ids(messages: list[dict[str, Any]]) -> set[str]:
    """Chunk ids whose *text* the model can read: tool results, not the prior id list.

    `v2.CITE` matches the brackets too, and comparing a bracketed id with the bare
    `source_chunk_id` matched nothing - the first run reported 0 coverage by source chunk while
    763 tool results carried those ids.
    """
    ids: set[str] = set()
    for message in messages:
        if message.get("role") != "tool":
            continue
        ids |= {found.strip("[]") for found in v2.CITE.findall(str(message.get("content") or ""))}
    return ids


def user_ids(messages: list[dict[str, Any]]) -> set[str]:
    """Chunk ids inside the user turn: the prior window, not the system's id list.

    A fact-in-window row carries no tool result at all; its source chunk is in the user
    message. Counting only tool results made every such stop invisible and forced the
    collector to search for a fact it had already been shown.
    """
    ids: set[str] = set()
    for message in messages:
        if message.get("role") != "user":
            continue
        ids |= {found.strip("[]") for found in v2.CITE.findall(str(message.get("content") or ""))}
    return ids


def visible_text(messages: list[dict[str, Any]]) -> str:
    """What the model can actually read: the question's fragments and the tool results.

    The system prompt's list of prior ids is *not* visible text - it names fragments the first
    pass checked, and the recovery block says so. Counting that list as the fact being present is
    how a refuser became a stop example.
    """
    return "\n".join(
        str(message.get("content") or "")
        for message in messages
        if message.get("role") in {"user", "tool"}
    )


def covers(messages: list[dict[str, Any]], question: dict[str, Any] | None) -> tuple[bool, bool]:
    """(fact visible, evidence class) for a state.

    The sharp test is the question's own `source_chunk_id` sitting in a tool result. The reference
    sentence in the visible text is the fallback for questions without a recorded source chunk.
    """
    if question is None:
        return False, False
    source = str(question.get("source_chunk_id") or "")
    if source and source in (tool_ids(messages) | user_ids(messages)):
        return True, True
    reference = str(question.get("reference") or "")
    visible = visible_text(messages)
    return (bool(reference) and bool(visible.strip()) and v2.fact_in(visible, reference)), False


def calls_of(message: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        call
        for call in (message.get("tool_calls") or [])
        if str((call.get("function") or {}).get("name")) == SEARCH_TOOL_NAME
    ]


def finish_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        call
        for call in (message.get("tool_calls") or [])
        if str((call.get("function") or {}).get("name")) == FINISH_TOOL_NAME
    ]


def states(record: dict[str, Any], question: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every point of a trace where the model had to act, in order.

    A state is a prompt plus what the trace did next: a search call, or the final message that is
    not part of `messages` (the plugin keeps it beside the transcript).
    """
    messages = record.get("messages") or []
    out: list[dict[str, Any]] = []
    for index, message in enumerate(messages):
        if message.get("role") != "assistant":
            continue
        prompt = messages[:index]
        if not any(item.get("role") == "user" for item in prompt):
            continue
        found, by_source = covers(prompt, question)
        calls = calls_of(message)
        finishes = finish_calls(message)
        out.append(
            {
                "prompt": prompt,
                "found": found,
                "by_source": by_source,
                "calls": calls,
                "finishes": finishes,
                "kind": "finish" if finishes else "search" if calls else "early-answer",
            }
        )
    final = (record.get("final") or {}).get("content") or ""
    if final and any(item.get("role") == "assistant" for item in messages):
        found, by_source = covers(messages, question)
        out.append(
            {
                "prompt": messages,
                "found": found,
                "by_source": by_source,
                "calls": [],
                "kind": "final",
            }
        )
    return out


def prior_ids(record: dict[str, Any]) -> list[str]:
    """The chunk ids the first pass was shown, from its own recovery block."""
    for message in record.get("messages") or []:
        if message.get("role") != "system":
            continue
        match = v2.SHOWN_IDS.search(str(message.get("content") or ""))
        if match:
            return [part.strip() for part in match.group(1).split(",") if part.strip()]
    return []


def prior_queries(record: dict[str, Any]) -> list[str]:
    queries: list[str] = []
    for message in record.get("messages") or []:
        for call in message.get("tool_calls") or []:
            arguments = v2.as_dict((call.get("function") or {}).get("arguments"))
            if isinstance(arguments, dict):
                queries.extend(str(item) for item in arguments.get("queries") or [])
    return list(dict.fromkeys(queries))


def system_prompt(record: dict[str, Any]) -> str:
    ids = prior_ids(record)
    if not ids:
        return SEARCHER_SYSTEM_PROMPT
    block = [
        SEARCHER_RECOVERY_PROMPT,
        "",
        f"Уже показанные chunk_id ({len(ids)}): {', '.join(ids)}",
    ]
    queries = prior_queries(record)
    if queries:
        block.append("Запросы первого прохода: " + "; ".join(queries[:8]))
    return f"{SEARCHER_SYSTEM_PROMPT}\n\n" + "\n".join(block)


def strip_forced_final(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The plugin's own nudge is not part of the decision a searcher has to make.

    Production ends an over-long loop by telling the model the tools are gone; a searcher stops
    because the window covers the fact, so a row that only stops after being told teaches the
    nudge instead of the judgement.
    """
    kept: list[dict[str, Any]] = []
    for message in messages:
        content = str(message.get("content") or "")
        if message.get("role") == "user" and content.startswith(FORCED_FINAL_PROMPT):
            continue
        kept.append(message)
    return kept


def finish_call(found: bool, seed: str) -> dict[str, Any]:
    digest = hashlib.sha256(f"{seed}:{found}".encode()).hexdigest()[:12]
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": f"call-{digest}",
                "type": "function",
                "function": {"name": FINISH_TOOL_NAME, "arguments": {"found": found}},
            }
        ],
    }


def search_call(call: dict[str, Any]) -> dict[str, Any]:
    arguments = v2.as_dict((call.get("function") or {}).get("arguments"))
    queries = [str(item) for item in (arguments or {}).get("queries") or [] if str(item).strip()]
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call.get("id") or "call-search",
                "type": "function",
                "function": {"name": SEARCH_TOOL_NAME, "arguments": {"queries": queries}},
            }
        ],
    }


def build_rows(
    record: dict[str, Any],
    question: dict[str, Any] | None,
    tools: list[dict[str, Any]],
    kwargs: dict,
) -> tuple[list[dict[str, Any]], collections.Counter[str]]:
    dropped: collections.Counter[str] = collections.Counter()
    states_ = states(record, question)
    if not states_:
        dropped["no_states"] += 1
        return [], dropped
    covered_at = next((index for index, state in enumerate(states_) if state["found"]), None)
    # A trace that never covered the fact must still end in a terminal row, or the dataset has no
    # example of giving up: with `limit = len(states_)` the last state fell into the search branch
    # and was dropped as an early answer, and the build reported zero give-up rows.
    limit = covered_at if covered_at is not None else len(states_) - 1
    dropped["over_search_states"] += sum(
        1 for state in states_[limit + 1 :] if state["kind"] in {"search", "final"}
    )
    rows: list[dict[str, Any]] = []
    for index, state in enumerate(states_):
        prompt = strip_forced_final(state["prompt"])
        if index < limit:
            if state["kind"] == "finish":
                # A finish before coverage is a false stop. Rebuilding it as a search would
                # invent queries; keeping it teaches giving up on a fact that exists.
                dropped["early_finish_state"] += 1
                continue
            if state["kind"] != "search":
                # The trace answered before the window covered the fact: the searcher's own move
                # is a search, and which queries it should have written is not in the data.
                dropped["early_answer_state"] += 1
                continue
            completion = search_call(state["calls"][0])
            variant = "search"
        elif index == limit:
            found = bool(state["found"])
            if question and question.get("unanswerable"):
                # The source document is removed by the collector. Whatever the teacher
                # claimed after seeing lookalike hits, the honest terminal move is false.
                found = False
            completion = finish_call(found, seed=str(record.get("query") or ""))
            variant = "stop" if found else "give-up"
        else:
            continue
        rows.append(
            {
                "prompt": [
                    {"role": "system", "content": system_prompt(record)},
                    *[
                        v2.normalized(message)
                        for message in prompt
                        if message.get("role") != "system"
                    ],
                ],
                "completion": [completion],
                "chat_template_kwargs": kwargs,
                "tools": tools,
                "meta": meta_of(record, question, state, variant),
            }
        )
    return rows, dropped


def meta_of(
    record: dict[str, Any], question: dict[str, Any] | None, state: dict[str, Any], variant: str
) -> dict[str, Any]:
    meta = record.get("meta") or {}
    reference = str((question or {}).get("reference") or "")
    strict = bool(reference) and sft_build.contains(visible_text(state["prompt"]), reference)
    return {
        "id": "",
        "found_verbatim": strict,
        "query": str(record.get("query") or ""),
        "split": "",
        "variant": variant,
        "family": variant,
        "fact_in_prompt": bool(state["found"]),
        "found_by_source_chunk": bool(state["by_source"]),
        "searches_in_trace": len(record.get("searches") or []),
        "document_id": str((question or {}).get("document_id") or ""),
        "reference": str((question or {}).get("reference") or ""),
        "source_chunk_id": str((question or {}).get("source_chunk_id") or ""),
        "fact_elsewhere": bool((question or {}).get("fact_elsewhere")),
        "fact_in_window": bool((question or {}).get("fact_in_window")),
        "unanswerable": bool((question or {}).get("unanswerable")),
        "bucket": str((question or {}).get("bucket") or ""),
        "source_in_index": bool((question or {}).get("source_in_index")),
        "category": str((question or {}).get("category") or ""),
        "namespace": meta.get("namespace", ""),
        "spec_sha256": meta.get("spec_sha256", ""),
        "index_hash": meta.get("index_hash", ""),
        "template_sha256": meta.get("template_sha256", ""),
        "question_split": str((question or {}).get("split") or ""),
        "reasoning": "",
    }


def fingerprint(row: dict[str, Any]) -> str:
    body = json.dumps([row["prompt"], row["completion"]], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def audit(row: dict[str, Any]) -> str | None:
    """Why this row must not be trained on, or None."""
    calls = row["completion"][0].get("tool_calls") or []
    if len(calls) != 1:
        return f"calls:{len(calls)}"
    function = calls[0].get("function") or {}
    name = str(function.get("name"))
    arguments = function.get("arguments")
    if not isinstance(arguments, dict):
        return "arguments-not-object"
    if name == FINISH_TOOL_NAME:
        if not isinstance(arguments.get("found"), bool):
            return "finish-without-found"
        if row["meta"]["variant"] not in {"stop", "give-up"}:
            return f"finish-in-{row['meta']['variant']}"
        if arguments["found"] != (row["meta"]["variant"] == "stop"):
            return "finish-disagrees-with-variant"
        if row["meta"]["variant"] == "give-up" and not row["meta"].get("unanswerable"):
            # A give-up is honest only in the world where the source document was removed.
            # A trace that merely failed to find a fact that exists teaches surrender.
            return "give_up_on_answerable"
        if row["meta"]["variant"] == "stop" and not (
            row["meta"]["found_by_source_chunk"] or row["meta"]["found_verbatim"]
        ):
            # Stopping is the behaviour being taught. A stop whose only evidence is the loose
            # matcher - numbers and half the words - teaches stopping before the fact is in hand.
            return "stop_without_evidence"
        return None
    if name != SEARCH_TOOL_NAME:
        return f"tool:{name}"
    queries = arguments.get("queries")
    if not isinstance(queries, list) or not 1 <= len(queries) <= 3:
        return "queries-shape"
    if any(not str(item).strip() for item in queries):
        return "queries-empty"
    if row["meta"]["variant"] != "search":
        return f"search-in-{row['meta']['variant']}"
    if row["meta"]["fact_in_prompt"]:
        # A search taught where the answer was already visible is the over-search habit.
        return "search_with_fact"
    return None


def inherited_splits(paths: list[pathlib.Path]) -> dict[str, str]:
    """Document -> split, taken from a dataset that already decided it.

    The searcher is measured against the same questions as the answerer it replaces, so its val
    must be the answerer's val. Recomputing the split from a different row set puts 22 of the 22
    stand questions into train, and a stand number measured on training prompts is not a number.
    """
    out: dict[str, str] = {}
    for path in paths:
        for name in ("train.jsonl", "val.jsonl", "test.jsonl"):
            file = path / name if path.is_dir() else path
            if not file.exists():
                continue
            for line in file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                meta = json.loads(line).get("meta") or {}
                document, split = str(meta.get("document_id") or ""), str(meta.get("split") or "")
                if document and split:
                    out[document] = split
    return out


def questions_index(paths: list[str]) -> dict[str, dict[str, Any]]:
    """The question file the collector read, keyed the same way the traces name their question."""
    if not paths:
        return v2.questions_index()
    out: dict[str, dict[str, Any]] = {}
    for item in paths:
        path = pathlib.Path(item).expanduser()
        files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
        for file in files:
            for row in v2.read_rows(file):
                query = str(row.get("query") or row.get("question") or "")
                if not query:
                    continue
                key = str(row.get("id") or "")
                if key:
                    out.setdefault(key, row)
                out.setdefault(norm(query), row)
    return out


def question_candidates(paths: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Every question with this normalized text, not just the first one.

    The plain set holds a fact-in-window row and a fact-elsewhere row for the same question
    text. The trace carries no id, so a dict keyed by text silently gives the fact-elsewhere
    trace the paired row's bucket, and the builder reports a bucket that is not in the trace.
    """
    if not paths:
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    seen: dict[str, set[str]] = {}
    for item in paths:
        path = pathlib.Path(item).expanduser()
        files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
        for file in files:
            for row in v2.read_rows(file):
                query = str(row.get("query") or row.get("question") or "")
                if not query:
                    continue
                key = norm(query)
                ident = str(row.get("id") or "")
                known = seen.setdefault(key, set())
                if ident in known:
                    continue
                known.add(ident)
                out.setdefault(key, []).append(row)
    return out


def resolve_question(
    record: dict[str, Any],
    index: dict[str, dict[str, Any]],
    candidates: dict[str, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    """Pick the question that produced this trace.

    `deep_traces` traces do not carry the input id; the same query can be both a paired
    fact-in-window row and a fact-elsewhere row. The initial user turn is the discriminator:
    a fact-in-window row has its source chunk in that window, a fact-elsewhere row does not,
    and a corpus-empty row is the only candidate marked `unanswerable`.
    """
    ident = str(record.get("id") or "")
    if ident and ident in index:
        return index[ident]
    query = norm(str(record.get("query") or ""))
    found = candidates.get(query) or []
    if not found:
        return index.get(query)
    if len(found) == 1:
        return found[0]
    unanswerable = [row for row in found if row.get("unanswerable")]
    if len(unanswerable) == 1:
        return unanswerable[0]
    # A trace that searched cannot be the fact-in-window row: that row stops on the window
    # it was given. This is the discriminator when neither source id is in the first turn.
    if record.get("searches"):
        elsewhere = [row for row in found if row.get("fact_elsewhere")]
        if len(elsewhere) == 1:
            return elsewhere[0]
    initial = ""
    for message in record.get("messages") or []:
        if message.get("role") == "user":
            initial = str(message.get("content") or "")
            break
    with_source = [
        row
        for row in found
        if row.get("source_chunk_id") and f"[{row['source_chunk_id']}]" in initial
    ]
    if len(with_source) == 1:
        return with_source[0]
    without_source = [
        row
        for row in found
        if row.get("source_chunk_id") and f"[{row['source_chunk_id']}]" not in initial
    ]
    if len(without_source) == 1:
        return without_source[0]
    in_window = [row for row in found if row.get("fact_in_window")]
    if len(in_window) == 1:
        return in_window[0]
    return found[0]


def template_sha(path: str) -> str:
    if not path:
        return v2.current_template()
    return hashlib.sha256(pathlib.Path(path).expanduser().read_bytes()).hexdigest()


def build(args: argparse.Namespace) -> int:
    traces: list[dict[str, Any]] = []
    skipped: collections.Counter[str] = collections.Counter()
    template = template_sha(getattr(args, "template", ""))
    for pattern in args.traces:
        for name in sorted(
            pathlib.Path(pattern).expanduser().parent.glob(pathlib.Path(pattern).expanduser().name)
        ):
            if str(name).endswith(("-summary.jsonl", ".provenance.json")):
                continue
            for record in v2.read_rows(name):
                if not isinstance(record.get("messages"), list) or record.get("error"):
                    skipped["not_a_trace"] += 1
                    continue
                meta = record.get("meta") or {}
                if not meta.get("index_hash") or not meta.get("template_sha256"):
                    skipped["no_trace_header"] += 1
                    continue
                if str(meta.get("template_sha256")) != template:
                    skipped["stale_template"] += 1
                    continue
                traces.append(record)
    if not traces:
        raise SystemExit(f"нет трейсов: {args.traces} (пропущено {dict(skipped)})")

    questions = questions_index(getattr(args, "questions", []))
    candidates = question_candidates(getattr(args, "questions", []))
    # The v1.1 header is only a fallback for a trace set collected without the question file.
    # Searcher rows always pass `--questions`, and the v1.1 directory is a Mac artefact that
    # does not exist on the Colab stand; reading it there is a hard crash, not a fallback.
    if questions:
        kwargs = {"enable_thinking": False}
    else:
        _, _, kwargs = v2.header()
    # The row must carry the tool block the serving plugin sends, not a copy of it that drifts:
    # the schema comes from the plugin, and the `k` cap from the budget the traces recorded.
    budgets = {int((record.get("limits") or {}).get("search_k") or 0) for record in traces}
    if len(budgets) != 1 or 0 in budgets:
        raise SystemExit(f"трейсы собраны с разными search_k: {sorted(budgets)}")
    search_k = budgets.pop()
    tools = [search_tool(max_k=search_k, max_queries=MAX_QUERIES), finish_tool()]
    tools_sha256 = hashlib.sha256(
        json.dumps(tools, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()

    dropped: collections.Counter[str] = collections.Counter()
    rejected: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in traces:
        question = resolve_question(record, questions, candidates)
        made, gone = build_rows(record, question, tools, kwargs)
        dropped.update({key: value for key, value in gone.items() if key != "over_search_states"})
        dropped["over_search_states"] += gone["over_search_states"]
        for row in made:
            reason = audit(row)
            if reason is not None:
                dropped[reason] += 1
                rejected.append({**row, "why": reason})
                continue
            digest = fingerprint(row)
            if digest in seen:
                dropped["duplicate"] += 1
                continue
            seen.add(digest)
            row["meta"]["id"] = (
                f"{row['meta']['document_id'] or 'q'}:{row['meta']['variant']}:{digest[:8]}"
            )
            rows.append(row)

    # Split by document, never by question: one document must not straddle train and val. The
    # answerer's decision is reused where it exists, so both datasets hold out the same documents.
    inherited = inherited_splits([pathlib.Path(item).expanduser() for item in args.split_from])
    if getattr(args, "questions", []):
        for question in questions.values():
            document = str(question.get("document_id") or "")
            split = str(question.get("split") or "")
            if document and split:
                inherited.setdefault(document, split)
    from_answerer = 0
    for row in rows:
        document = row["meta"]["document_id"]
        if document in inherited:
            row["meta"]["split"] = inherited[document]
            from_answerer += 1
        else:
            row["meta"]["split"] = sft_build.split_of(document or row["meta"]["id"])
    train = [row for row in rows if row["meta"]["split"] == "train"]
    val = [row for row in rows if row["meta"]["split"] == "val"]
    test = [row for row in rows if row["meta"]["split"] == "test"]

    counts = collections.Counter(row["meta"]["variant"] for row in rows)
    report = {
        "traces": len(traces),
        "skipped": dict(skipped),
        "rows": len(rows),
        "train": len(train),
        "val": len(val),
        "test": len(test),
        "variants": dict(counts),
        "buckets": dict(
            collections.Counter(row["meta"]["bucket"] for row in rows if row["meta"]["bucket"])
        ),
        "found_by_source_chunk": sum(1 for row in rows if row["meta"]["found_by_source_chunk"]),
        "found_verbatim": sum(1 for row in rows if row["meta"]["found_verbatim"]),
        "dropped": dict(dropped),
        "documents": len(
            {row["meta"]["document_id"] for row in rows if row["meta"]["document_id"]}
        ),
        # Which split decision came from the answerer and which fell back to the hash: the stand
        # compares against a table measured on the answerer's val, so this number is the promise
        # that both files hold out the same documents.
        "split_inherited": from_answerer,
        "split_fallback": len(rows) - from_answerer,
        "index_hashes": sorted({row["meta"]["index_hash"] for row in rows}),
        "tools_sha256": tools_sha256,
        "search_k": search_k,
        "templates": sorted({row["meta"]["template_sha256"] for row in rows}),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    for name, part in (("train", train), ("val", val), ("test", test)):
        with (args.out / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
            for row in part:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    with (args.out / "dropped.jsonl").open("w", encoding="utf-8") as handle:
        for row in rejected:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    (args.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deep_search_rows", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    build_parser = sub.add_parser("build", help="собрать набор для искателя из трейсов")
    build_parser.add_argument("--traces", action="append", default=[])
    build_parser.add_argument("--out", type=pathlib.Path, required=True)
    build_parser.add_argument(
        "--questions",
        action="append",
        default=[],
        help="question file(s) from searcher_prepare; default: the old deep-v2 question index",
    )
    build_parser.add_argument(
        "--template",
        default="",
        help="spec template whose hash the traces recorded; default: labs/specs/replay-giga-deep-trace.yaml",
    )
    build_parser.add_argument(
        "--split-from",
        action="append",
        default=[],
        help="чей split наследовать (по умолчанию deep-v2: те же вопросы на стенде)",
    )
    build_parser.set_defaults(func=build)
    args = parser.parse_args(argv)
    if not args.traces:
        args.traces = [
            str(v2.TRACE_DIR / "deep-only-s*.jsonl"),
            str(v2.TRACE_DIR / "deep-replay-mac.jsonl"),
        ]
    if not args.split_from and not args.questions:
        args.split_from = [str(v2.STATE / "sft/dataset/deep-v2")]
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
