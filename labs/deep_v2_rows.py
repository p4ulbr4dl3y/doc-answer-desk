"""Build and check the deep SFT rows for v2 from the collected traces.

v1.1 was trained on rows whose prompt already held the refusal and the shown ids: the model
learned to retry after a miss, and nothing else. It answered when it should have refused
(`refusal_right` 0/10) and almost never searched twice (`mean_tool_calls` 1.0). Three families
were missing or drowned, and this script is where they come from:

  first-search  the escalation turn: system with the recovery block and the ids it lists, the
                user turn with the plain refusal and the fragments it saw, target is a tool
                call. The window is dry or unhelpful, so the only way to answer is to search;
  second-search prompt ends with a tool result that does not hold the fact, target is another
                search. Out of 705 old traces only 131 have a second search at all;
  answer        prompt holds the fact, target is the answer with a citation. The fact is
                re-checked with `fact_in` against the row's reference: v1.1 trusted the label
                and taught 307 answers with no fact in the window, which is exactly the trade
                that bought `number_recall` 0.912 at `refusal_right` 0.

Every row is cut from a trace, never re-rendered: `prompt` is the message list the model
actually saw, `completion` the message it actually produced. `check` then asserts the things a
row can silently get wrong - the fact is really in the prompt, the target is really the next
step, the split is by document, nothing is duplicated - and can replay rows through a live
stand to prove the stored hits are the hits the index returns today.

    uv run python labs/deep_v2_rows.py build --out ~/.cache/ocrrag/sft/dataset/deep-v2
    uv run python labs/deep_v2_rows.py check --dir ~/.cache/ocrrag/sft/dataset/deep-v2
    uv run python labs/deep_v2_rows.py check --dir ... \
        --spec ~/.cache/ocrrag/deep-trace/spec-fresh-mac.yaml --replay 20
"""

from __future__ import annotations

import argparse
import copy
import glob
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from deep_fact import fact_in, norm

try:  # the deployed marker readers, so the audit cannot drift from the pipeline
    from ocrrag_lib_answer.text import opens_with_denial as _opens_with_denial
    from ocrrag_lib_answer.text import refusal as _refusal
except ImportError:  # pragma: no cover - a bare checkout without the packages installed
    _opens_with_denial = None
    _refusal = None

STATE = Path.home() / ".cache/ocrrag"
TRACE_DIR = STATE / "deep-trace"
V11 = STATE / "sft" / "dataset" / "deep-v1.1"
DEPLOYED_NAMESPACE = "distill-ocr_uocr2-q4km-ru-20261028_giga_1024_2021b1ed"
SHOWN_MARK = "Уже найден"
# The collected traces ran with `max_steps: 4`. A trace that used all four hit the ceiling:
# its searches were as good as the loop allows, so a refusal there is about the window, not
# about the model stopping early.
EXHAUSTED_STEPS = 4
# A citation is a chunk id in brackets: `[3db8214eab2811e4]`. A bracket with prose is not one.
DENIAL = re.compile(r"^[\s*_`#>]*ОТКАЗ\s*[:：—–-]", re.IGNORECASE)
# The plugin's own placeholder, not a model sentence: `Reply(content=EMPTY_ANSWER)` when the
# deadline left no room for a final call, and `if not text: text = EMPTY_ANSWER` after an empty
# generation. A row whose target is this teaches the harness, not the decision.
EMPTY_ANSWER = "Не удалось сформулировать ответ по найденным фрагментам."
CITE = re.compile(r"\[[0-9a-f]{8,}\]")
# The same id, captured: the window of a row and the prior list must share the real ids.
IDENT = re.compile(r"\[([0-9a-f]{8,})\]")
# The escalation block's list of fragments the first pass already paid for.
SHOWN_IDS = re.compile(r"Уже показанные chunk_id \(\d+\): ([0-9a-f, ]+)")
# The first line of the plugin's recovery prompt: the block that marks an escalation prompt.
# Imported rather than pasted so a change to the wording fails the check instead of passing it.
try:  # pragma: no cover - the lab runs without the plugin only when nothing is checked
    from ocrrag_plugin_answerer_agent.settings import RECOVERY_SYSTEM_PROMPT as _RECOVERY

    PRIOR_MARK = _RECOVERY.splitlines()[0].strip()
except Exception:
    PRIOR_MARK = "Режим глубокого поиска"


# ------------------------------------------------------------------ reading


def read_rows(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def questions_index() -> dict[str, dict[str, Any]]:
    """Question -> the reference, document and split recorded for it.

    Traces do not carry a reference answer: the teacher produced one, and `fact_in` needs the
    value the question is about. `deep-rows` is where that value lives, joined by the question.
    """
    index: dict[str, dict[str, Any]] = {}
    for name in ("deep-rows.jsonl",):
        path = TRACE_DIR / name
        if not path.exists():
            continue
        for row in read_rows(path):
            index[norm(str(row.get("query") or ""))] = row
    return index


def split_system(text: str) -> tuple[str, str]:
    """A deployed system prompt as (base, escalation block).

    The base is identical for every row; the block under it is per-row data - the chunk ids
    the first pass was shown and the queries it ran. Copying a whole `system` message from
    one row is how v2 was first assembled: all 1238 rows carried the same 13 ids of a
    different question, and the trainer learned that the list is decoration.
    """
    index = text.find(PRIOR_MARK)
    if index < 0:
        return text.strip(), ""
    return text[:index].strip(), text[index:].strip()


def current_template() -> str:
    """The hash of the plugin prompt template the dataset is meant to match."""
    from deep_traces import TEMPLATE, _sha256_file

    return _sha256_file(TEMPLATE)


def header() -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """The base system prompt, the tool schema and the template flags every row must share.

    Taken from v1.1 because it is the deployed shape: 1258 rows were rendered with exactly
    these and the trainer accepted them. Only the base is reused - the escalation block of
    v1.1 row 0 belongs to its own question, not to every row of the new set.
    """
    rows = read_rows(V11 / "train.jsonl")
    tools = rows[0].get("tools") or []
    kwargs = rows[0].get("chat_template_kwargs") or {}
    system = next(m for m in rows[0]["prompt"] if m["role"] == "system")
    base, _ = split_system(str(system.get("content") or ""))
    return base, tools, kwargs


# ------------------------------------------------------------------ cutting


def as_dict(arguments: Any) -> Any:
    """Tool arguments leave the trace as a JSON string and enter the dataset as an object.

    The trainer's chat template renders either one, but v1.1 holds objects and a mixed column
    is the kind of difference that only shows up as a weird loss halfway through a run. The
    LFM3 template is stricter than its dataset: it raises `Tool call arguments must be a
    mapping` on the string form, and that raise lands at hour one of a GPU session.
    """
    if not isinstance(arguments, str):
        return arguments
    try:
        return json.loads(arguments)
    except ValueError:
        return {"raw": arguments}


def normalized(message: dict[str, Any]) -> dict[str, Any]:
    """One prompt message with every tool call's arguments as an object.

    Earlier turns of a trace carry the model's own calls with arguments as JSON text; only
    the target was normalised before, so 711 of 1231 rows failed to render through the real
    template while `check` was green - it never applied the template.
    """
    calls = message.get("tool_calls") or []
    if not calls:
        return message
    return {
        **message,
        "tool_calls": [
            {
                **call,
                "function": {
                    **(call.get("function") or {}),
                    "arguments": as_dict((call.get("function") or {}).get("arguments")),
                },
            }
            for call in calls
        ],
    }


def target_of(message: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"role": "assistant", "content": message.get("content")}
    calls = message.get("tool_calls") or []
    if calls:
        out["content"] = None
        out["tool_calls"] = [
            {
                **call,
                "function": {
                    **call.get("function", {}),
                    "arguments": as_dict(call.get("function", {}).get("arguments")),
                },
            }
            for call in calls
        ]
    return out


def refusal_like(text: str, *signs: str) -> bool:
    body = norm(text)
    return any(sign in body for sign in signs) or body.startswith("отказ")


def cut(record: dict[str, Any], question: dict[str, Any] | None) -> Iterator[dict[str, Any]]:
    """Every (prompt, target) pair a trace contains, oldest prompt first."""
    messages = record.get("messages") or []
    reasonings = (record.get("reasonings") or {}).get("steps") or []
    searches = record.get("searches") or []
    meta = record.get("meta") or {}
    query = str(record.get("query") or "")
    head = messages[0] if messages and messages[0].get("role") == "system" else {}
    _, recovery = split_system(str(head.get("content") or ""))
    reference = str((question or {}).get("reference") or "")
    document = str((question or {}).get("document_id") or "")
    split = str((question or {}).get("split") or "")

    searched = 0
    for index, message in enumerate(messages):
        if message.get("role") != "assistant":
            continue
        prompt = messages[:index]
        prompt_text = "\n".join(str(m.get("content") or "") for m in prompt)
        has_shown = SHOWN_MARK in prompt_text
        searched += 1 if message.get("tool_calls") else 0
        target = target_of(message)
        kind = (
            "search"
            if message.get("tool_calls")
            else (
                "refuse"
                if refusal_like(str(message.get("content") or ""), "не удалось", "нет сведений")
                else "answer"
            )
        )
        if not any(m["role"] == "user" for m in prompt):
            continue
        # A family is what the target teaches, not where it sits: the first search after a
        # refusal is still a first search, and calling it "second" is how v1.1 ended up with a
        # count that looked like 236 second searches when only 131 traces had two.
        tool_before = len([m for m in prompt if m["role"] == "tool"])
        family = {"search": "second-search" if tool_before else "first-search"}.get(kind, kind)
        yield {
            "prompt": prompt,
            "completion": target,
            "family": family,
            "kind": kind,
            "recovery": recovery,
            "fact": bool(reference) and fact_in(prompt_text, reference) if reference else None,
            "searched": searched,
            "has_shown": has_shown,
            "query": query,
            "reference": reference,
            "document_id": document,
            "split": split,
            "fact_elsewhere": bool((question or {}).get("fact_elsewhere")),
            "category": str((question or {}).get("category") or ""),
            "namespace": meta.get("namespace", ""),
            "spec_sha256": meta.get("spec_sha256", ""),
            "index_hash": meta.get("index_hash", ""),
            "template_sha256": meta.get("template_sha256", ""),
            "reasoning": reasonings[len(reasonings) - len(messages) + index]
            if 0 <= len(reasonings) - len(messages) + index < len(reasonings)
            else "",
            "searches": len(searches),
        }

    # The final answer is not a message: the loop stops after the last tool result and the
    # reply is kept beside the transcript. It is still the step the model must learn.
    final = (record.get("final") or {}).get("content") or ""
    if final:
        prompt = messages
        prompt_text = "\n".join(str(m.get("content") or "") for m in prompt)
        last = [m for m in messages if m.get("role") == "assistant"]
        if last:
            kind = "refuse" if refusal_like(final, "не удалось", "нет сведений") else "answer"
            yield {
                "prompt": prompt,
                "completion": {"role": "assistant", "content": final},
                "family": kind,
                "kind": kind,
                "recovery": recovery,
                "fact": bool(reference) and fact_in(prompt_text, reference) if reference else None,
                "searched": len(searches),
                "has_shown": SHOWN_MARK in prompt_text,
                "query": query,
                "reference": reference,
                "document_id": document,
                "split": split,
                "fact_elsewhere": bool((question or {}).get("fact_elsewhere")),
                "category": str((question or {}).get("category") or ""),
                "namespace": meta.get("namespace", ""),
                "spec_sha256": meta.get("spec_sha256", ""),
                "index_hash": meta.get("index_hash", ""),
                "template_sha256": meta.get("template_sha256", ""),
                "reasoning": (record.get("reasonings") or {}).get("final") or "",
                "searches": len(searches),
            }


def fingerprint(row: dict[str, Any]) -> str:
    body = json.dumps([row["prompt"], row["completion"]], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def prompt_text(row: dict[str, Any]) -> str:
    return "\n".join(str(m.get("content") or "") for m in row["prompt"])


def system_text(row: dict[str, Any]) -> str:
    return next(
        (str(m.get("content") or "") for m in row["prompt"] if m.get("role") == "system"),
        "",
    )


def prior_chunk_ids(text: str) -> set[str]:
    """The chunk ids the escalation block lists as already shown by the first pass."""
    found: set[str] = set()
    for block in SHOWN_IDS.finditer(text):
        found.update(part.strip() for part in block.group(1).split(",") if part.strip())
    return found


def window_chunk_ids(prompt: list[dict[str, Any]]) -> set[str]:
    """The fragments of the escalation turn: the first user message, the one with the question."""
    first = next((m for m in prompt if m.get("role") == "user"), None)
    return set(IDENT.findall(str((first or {}).get("content") or "")))


# ------------------------------------------------------------------ building


def to_dataset_row(cut_row: dict[str, Any], head: tuple) -> dict[str, Any]:
    base, tools, kwargs = head
    # The prompt is the trace's own list; only the system message is rebuilt, from the
    # byte-identical base plus this trace's own escalation block. Rebuilding the base keeps
    # one prompt across both sets; keeping the trace's block keeps the prior ids true.
    content = base if not cut_row["recovery"] else f"{base}\n\n{cut_row['recovery']}"
    system = {"role": "system", "content": content}
    prompt = [system] + [normalized(m) for m in cut_row["prompt"] if m["role"] != "system"]
    meta = {
        "id": "{}:{}:{}".format(
            cut_row["document_id"] or "q", cut_row["family"], fingerprint(cut_row)[:8]
        ),
        "query": cut_row["query"],
        # The file a row lands in is the split the trainer sees; it is set in `build`.
        "split": "",
        # The question's own split in the plain set, kept for provenance only: it is not
        # document-disjoint and must never decide where the row goes.
        "question_split": cut_row["split"],
        "variant": cut_row["family"],
        "family": cut_row["family"],
        "fact_in_prompt": cut_row["fact"],
        "has_shown_ids": cut_row["has_shown"],
        "searched": cut_row["searched"],
        "searches_in_trace": cut_row["searches"],
        "document_id": cut_row["document_id"],
        "reference": cut_row["reference"],
        "namespace": cut_row["namespace"],
        "spec_sha256": cut_row["spec_sha256"],
        # Shape drift is silent: a row cut against another index or another chat template
        # teaches a window and a prompt the deployed model will never see. `check` requires
        # one value per file, so a mixed build shows up as a number, not as a bad eval.
        "index_hash": cut_row.get("index_hash", ""),
        "template_sha256": cut_row.get("template_sha256", ""),
        "fact_elsewhere": cut_row["fact_elsewhere"],
        "category": cut_row["category"],
        "reasoning": cut_row["reasoning"],
    }
    return {
        "prompt": prompt,
        "completion": [cut_row["completion"]],
        "chat_template_kwargs": kwargs,
        "tools": tools,
        "meta": meta,
    }


def parse_repeat(text: str) -> dict[str, int]:
    """`refuse=4,second-search=3` -> {family: times}."""
    out: dict[str, int] = {}
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        family, _, times = part.partition("=")
        if not times:
            raise SystemExit(f"--repeat: ожидалось family=times, получено {part!r}")
        try:
            count = int(times)
        except ValueError:
            raise SystemExit(f"--repeat: {family!r} -> не число: {times!r}") from None
        if count < 1:
            raise SystemExit(f"--repeat: множитель {family} должен быть >= 1")
        out[family.strip()] = count
    return out


def repeat_rows(
    rows: list[dict[str, Any]], repeat: dict[str, int], seed: int, cap: int = 0
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Copy whole families until the rare habits stop being noise.

    The dataset is cut from what the teacher did, so its mix is the mix of his behaviour:
    `refuse` is 3.6% of the rows and `second-search` 9%, and 2 epochs over 1231 rows show the
    model each of those about ten times. Repeating a family is the only lever that does not
    throw away positive rows, which v1.1 paid for with `refusal_right` 0.

    Copies are marked (`mix_copy`), so the duplicate gate can still tell a decision from an
    accident, and every copy carries the same prompt and target: no re-rendering, no drift.
    """
    if not repeat:
        return rows, {}
    out = list(rows)
    copies: Counter[str] = Counter()
    for family, times in sorted(repeat.items()):
        pool = [row for row in rows if str(row["meta"]["family"]) == family]
        if not pool:
            continue
        order = sorted(pool, key=lambda row: _mix_key(row, seed))
        for generation in range(1, times):
            for row in order:
                if cap and len(out) >= cap:
                    break
                clone = copy.deepcopy(row)
                clone["meta"]["mix_copy"] = generation
                clone["meta"]["id"] = f"{row['meta']['id']}#{generation}"
                out.append(clone)
                copies[family] += 1
    out.sort(key=lambda row: _mix_key(row, seed))
    return out, dict(copies)


def _mix_key(row: dict[str, Any], seed: int) -> str:
    return hashlib.sha256(f"{seed}:{row['meta']['id']}".encode()).hexdigest()


def shares(rows: list[dict[str, Any]]) -> dict[str, float]:
    counts = Counter(str(row["meta"]["family"]) for row in rows)
    total = len(rows) or 1
    return {family: round(count / total, 4) for family, count in sorted(counts.items())}


def document_bucket(document: str) -> int:
    """A document's place in [0, 100), stable across rebuilds by construction.

    Sorting the document ids and taking the first N is not stable: adding a trace for a new
    document shifts the slice, and every metric moves for a reason nobody asked about. A hash
    of the id keeps a document on the same side of the split no matter how many rows it grows.
    """
    return int(hashlib.sha256(document.encode()).hexdigest()[:8], 16) % 100


def val_documents(rows: list[dict[str, Any]], share: float) -> set[str]:
    """Which documents hold out for val: a hashed slice, widened until every family is in it.

    A val that only holds `answer` rows measures recall and nothing else - the refusals and the
    dry second search are the decisions the whole escalation exists for, and a family that never
    appears in val is a family nobody measures. Documents stay the unit: widening the slice
    never splits a document between the two files.
    """
    counts: dict[str, Counter[str]] = {}
    for row in rows:
        document = row["document_id"]
        if document:
            counts.setdefault(document, Counter())[str(row["family"])] += 1
    edge = max(1, round(share * 100))
    chosen = sorted(document for document in counts if document_bucket(document) < edge)
    families = {family for document in chosen for family in counts[document]}
    for family in ("refuse", "second-search", "answer", "first-search"):
        if family in families:
            continue
        # The smallest document that carries the family, so one rare family does not drag a
        # quarter of the corpus into val; ties broken by the family count, then by id.
        candidates = sorted(
            (
                document
                for document in counts
                if document not in chosen and counts[document][family]
            ),
            key=lambda document: (
                sum(counts[document].values()),
                -counts[document][family],
                document,
            ),
        )
        if candidates:
            chosen.append(candidates[0])
            families.add(family)
    return set(chosen)


def build(args: argparse.Namespace) -> int:
    traces = []
    skipped = Counter()
    for pattern in args.traces:
        for name in sorted(glob.glob(str(Path(pattern).expanduser()))):
            if name.endswith(("-summary.jsonl", ".provenance.json")):
                # `deep-fresh-*.jsonl` also matches the one-line summary of the same run: a
                # Summary file has no transcript and must never reach the cutter.
                continue
            for record in read_rows(Path(name)):
                if not isinstance(record.get("messages"), list):
                    skipped["not_a_trace"] += 1
                    continue
                if record.get("error"):
                    skipped["error"] += 1
                    continue
                # A bare transcript - system and the question, no prior turn - is a shape the
                # deployed agent never sees: it always arrives with a refusal and the ids the
                # first answerer checked. Such a trace must go through `replay` first.
                meta = record.get("meta") or {}
                if not meta.get("index_hash") or not meta.get("template_sha256"):
                    # A trace written before the header was recorded cannot prove which index
                    # and which plugin prompt produced it; the row would claim a provenance
                    # nobody can check.
                    skipped["no_trace_header"] += 1
                    continue
                if str(meta.get("template_sha256")) != current_template():
                    # The plugin's prompt builder changed after this trace was collected. The
                    # transcript is the old builder's, so the row teaches a shape the deployed
                    # pass no longer produces - the drift the one-template gate exists for.
                    skipped["stale_template"] += 1
                    continue
                roles = {m.get("role") for m in record.get("messages") or []}
                if not args.allow_bare and "assistant" not in roles:
                    skipped["bare_trace"] += 1
                    continue
                traces.append(record)
    if not traces:
        raise SystemExit(
            f"не найдено ни одного пригодного трейса: {args.traces} (пропущено {dict(skipped)})"
        )
    questions = questions_index()
    head = header()

    cuts: list[dict[str, Any]] = []
    for record in traces:
        entry = questions.get(norm(str(record.get("query") or "")))
        cuts.extend(cut(record, entry))

    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    dropped = Counter()
    # Nothing disappears silently: every rejected cut is written down with its reason, so the
    # dataset can be argued with instead of trusted - the plain set learned this the hard way.
    rejected: list[dict[str, Any]] = []

    def reject(reason: str, row: dict[str, Any]) -> None:
        dropped[reason] += 1
        rejected.append(
            {
                "reason": reason,
                "family": row["kind"],
                "searches": row["searches"],
                "document_id": row["document_id"],
                "query": str(row["query"])[:200],
            }
        )

    for row in cuts:
        key = fingerprint(row)
        if key in seen:
            reject("duplicate", row)
            continue
        seen.add(key)
        unique.append(row)

    # The fact is checked on the row that will be trained, not on the cut: the system message
    # is swapped for the deployed one, and a rule applied to a different text than the trainer
    # sees is how a gate passes while the data is wrong.
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    kept: list[dict[str, Any]] = []
    dataset: list[dict[str, Any]] = []
    for row in unique:
        dataset_row = to_dataset_row(row, head)
        reference = row["reference"]
        fact = fact_in(prompt_text(dataset_row), reference) if reference else None
        dataset_row["meta"]["fact_in_prompt"] = fact
        row["fact"] = fact
        if not row["recovery"]:
            # No escalation block means the trace was cut from a prompt the deployed deep
            # pass never sees: there are no prior ids to keep out of the next search.
            reject("no_recovery_block", row)
            continue
        if str(dataset_row["completion"][0].get("content") or "").strip() == EMPTY_ANSWER:
            # The pipeline writes this sentence itself when the model says nothing; learning it
            # means learning to say nothing in the states that matter most.
            reject("empty_answer_fallback", row)
            continue
        if row["kind"] == "answer" and fact is False:
            reject("answer_without_fact", row)
            continue
        # Where the fact sits decides what a refusal teaches. In a tool result it is on screen
        # and the model gave up with the answer in front of it; in the question or in the prior
        # block it was never retrieved, so refusing is the grounded move.
        window_fact = fact_in(window_text(row["prompt"]), reference) if reference else None
        if row["kind"] == "refuse" and row["fact_elsewhere"] and row["searches"] < EXHAUSTED_STEPS:
            # The corpus holds the fact, the plain pass missed it, and this trace stopped early.
            # Refusing after a query that was never pushed teaches giving up on an answerable
            # question - the trade that bought v1.1 `refusal_right` and then cost `number_recall`.
            reject("refuse_on_answerable_early", row)
            continue
        if row["kind"] == "refuse" and window_fact is True:
            # The window held the fact and the model gave up anyway: this is the failure the
            # reward, not the dataset, is supposed to punish. `fact_in` also fires when the
            # refusal itself names the metric, so this drops the few rows where the label
            # and the value part ways - losing them is cheaper than teaching a bad refusal.
            reject("refuse_with_fact", row)
            continue
        body = str(dataset_row["completion"][0].get("content") or "")
        if row["kind"] == "refuse" and CITE.search(body):
            # The deployed pass re-reads the body: a refusal whose markers resolve is an
            # answer (`refused = denied is not None and not citations`). Training it as a
            # refusal teaches a sentence the pipeline will label the other way round.
            reject("refuse_with_citation", row)
            continue
        if row["kind"] == "answer" and is_denial(body):
            # Same rule in the other direction: an answer that opens with the refusal marker
            # is flipped to a refusal by the second pass. One body, one meaning.
            reject("answer_opens_with_refusal", row)
            continue
        if row["kind"] == "search" and fact is True:
            # Searching again while the answer is already on screen is the habit that reached
            # 298 of the old cuts. `second-search` must mean the window was dry.
            reject("search_with_fact", row)
            continue
        if row["kind"] == "search" and row["searches"] == 0:
            reject("search_without_trace", row)
            continue
        if row["kind"] == "answer" and not CITE.search(body):
            reject("answer_without_citation", row)
            continue
        if row["kind"] == "answer" and cites_unseen_fragment(dataset_row, body):
            reject("answer_cites_unseen_fragment", row)
            continue
        if row["kind"] == "refuse" and row["fact_elsewhere"]:
            # Searched to the step ceiling and still came back empty: the refusal is honest, the
            # retrieval failed. Kept, marked, and never repeated - `over_decline` is the metric
            # this row could move, so it should not weigh more than once.
            dataset_row["meta"]["exhausted"] = True
            dropped["refuse_on_answerable_exhausted_kept"] += 1
        kept.append(row)
        dataset.append(dataset_row)

    # Split by document, never by question: the same document asks many questions, and a
    # question split leaks its document into val.
    documents = {row["document_id"] for row in kept if row["document_id"]}
    val_docs = val_documents(kept, float(args.val_share)) if args.val_share else set()

    train, val = [], []
    for row, dataset_row in zip(kept, dataset, strict=False):
        if row["document_id"] in val_docs:
            val.append(dataset_row)
        else:
            train.append(dataset_row)

    # Repeats live in train only: val exists to measure, and a copied val row would weigh
    # twice in the same metric while looking like two independent questions.
    repeat = parse_repeat(getattr(args, "repeat", "") or "")
    train, copies = repeat_rows(
        train, repeat, int(getattr(args, "seed", 7)), int(getattr(args, "max_rows", 0))
    )

    for name, rows in (("train.jsonl", train), ("val.jsonl", val)):
        split = name.removesuffix(".jsonl")
        with (out / name).open("w", encoding="utf-8") as sink:
            for row in rows:
                # `deep_sft.py` repacks by `meta.split`, so it must name the file, not the
                # question's split in the plain set - that one is not document-disjoint.
                row["meta"]["split"] = split
                sink.write(json.dumps(row, ensure_ascii=False) + "\n")

    systems = {json.dumps([m for m in row["prompt"] if m["role"] == "system"]) for row in dataset}
    priors = {tuple(sorted(prior_chunk_ids(system_text(row)))) for row in dataset}
    report = {
        "traces": len(traces),
        "skipped": dict(skipped),
        "cuts": len(cuts),
        "unique_cuts": len(unique),
        "rows": len(kept),
        "train": len(train),
        "val": len(val),
        "dropped": dict(dropped),
        "families": dict(Counter(row["family"] for row in kept)),
        "shares": shares(train),
        "repeat": repeat,
        "mix_copies": copies,
        "fact": dict(Counter(str(row["fact"]) for row in kept)),
        "shown_ids_in_prompt": sum(1 for row in kept if row["has_shown"]),
        "distinct_systems": len(systems),
        "distinct_prior_lists": len(priors),
        "prior_ids_cover_window": sum(
            1
            for row in dataset
            if window_chunk_ids(row["prompt"]) <= prior_chunk_ids(system_text(row))
        ),
        "searched": dict(Counter(row["searched"] for row in kept)),
        "documents": len(documents),
        "val_documents": len(val_docs),
        "index_hashes": sorted({str(row.get("index_hash") or "") for row in kept}),
        "templates": sorted({str(row.get("template_sha256") or "") for row in kept}),
        "namespaces": dict(Counter(row["namespace"] for row in kept)),
        "refuse_answerable": sum(
            1 for row in kept if row["kind"] == "refuse" and row["fact_elsewhere"]
        ),
    }
    (out / "dropped.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in rejected),
        encoding="utf-8",
    )
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


# ------------------------------------------------------------------ checking


def check(args: argparse.Namespace) -> int:
    directory = Path(args.dir).expanduser()
    rows = {name: read_rows(directory / name) for name in ("train.jsonl", "val.jsonl")}
    problems: list[str] = []
    stats: dict[str, Counter] = {}
    every = [row for items in rows.values() for row in items]

    for name, items in rows.items():
        if not items:
            # A build with `--val-share 0` writes an empty file on purpose; "one base prompt"
            # is a claim about rows, and there are none.
            continue
        families = Counter(row["meta"]["family"] for row in items)
        stats[name] = families
        bases = {split_system(system_text(row))[0] for row in items}
        if len(bases) != 1:
            # The base prompt is the deployed one and must not drift between rows. The
            # escalation block under it is per-row data and must differ - that is the line
            # v2 was built for, so the check asserts the base and leaves the block free.
            problems.append(f"{name}: {len(bases)} разных базовых промптов")
        tools = {json.dumps(row.get("tools"), sort_keys=True) for row in items}
        if len(tools) != 1:
            problems.append(f"{name}: {len(tools)} разных tools-схем")
        hashes = {str(row["meta"].get("index_hash") or "") for row in items}
        if len(hashes) > 1:
            # Two indices in one file mean two different windows for the same question: the
            # model learns "what the index returned in November", not "what retrieval gives".
            problems.append(f"{name}: {len(hashes)} разных index_hash - форма дрейфует")
        templates = {str(row["meta"].get("template_sha256") or "") for row in items}
        if len(templates) > 1:
            problems.append(f"{name}: {len(templates)} разных шаблонов в meta")
        for row in items:
            meta = row["meta"]
            text = prompt_text(row)
            # The fact gate reads the tool window, like `build` does: the question itself can
            # repeat a prefix of the reference ("Каким постановлением ... от 15.01.2026"), and
            # counting that as "the fact is shown" failed 20 honest refusals. What the model can
            # answer from is the window, not the question.
            window_side = window_text(row["prompt"])
            if not row["completion"]:
                problems.append("{}: пустая цель у {}".format(name, meta.get("id")))
                continue
            target = row["completion"][0]
            system = system_text(row)
            if PRIOR_MARK not in system:
                # A row without the recovery block trains a context the agent never sees:
                # in production the deep pass always arrives with the prior refusal.
                problems.append("{}: нет блока отказа в system {}".format(name, meta["id"]))
            if meta.get("split") != name.removesuffix(".jsonl"):
                # `deep_sft.py` repacks by `meta.split`: a row whose meta names another split
                # moves to it, and the document split that keeps val honest is gone.
                problems.append(
                    "{}: meta.split={!r} в файле {}".format(name, meta.get("split"), name)
                )
            first_user = next((m for m in row["prompt"] if m.get("role") == "user"), {})
            turn = str(first_user.get("content") or "")
            prior = prior_chunk_ids(system)
            window = window_chunk_ids(row["prompt"])
            if "Вопрос: " not in turn:
                problems.append("{}: первый user - не ход эскалации {}".format(name, meta["id"]))
            elif "Ответ предыдущей попытки" not in turn:
                problems.append(
                    "{}: в ходе эскалации нет отказа первого прохода {}".format(name, meta["id"])
                )
            if window and not window <= prior:
                # The one thing v2 exists for: every fragment in the window is a fragment the
                # first pass already paid for, so the block's list must cover the window.
                # A frozen list copied from another row reads as decoration and teaches that.
                problems.append(
                    "{}: {} фрагментов окна вне списка показанных {}".format(
                        name, len(window - prior), meta["id"]
                    )
                )
            tool_messages = sum(1 for m in row["prompt"] if m.get("role") == "tool")
            if meta["family"] == "first-search" and not target.get("tool_calls"):
                problems.append("{}: first-search без tool_call {}".format(name, meta["id"]))
            if meta["family"] == "first-search" and tool_messages:
                problems.append("{}: first-search после поиска {}".format(name, meta["id"]))
            if meta["family"] == "second-search" and not tool_messages:
                problems.append(
                    "{}: second-search без результата поиска {}".format(name, meta["id"])
                )
            if (
                meta["family"] == "refuse"
                and meta.get("fact_elsewhere")
                and not meta.get("exhausted")
            ):
                # The corpus holds the fact and the trace stopped before the ceiling: `build`
                # drops these as `refuse_on_answerable_early`. A refusal after four searches is
                # honest and kept with `meta.exhausted`, so it is not a problem here.
                problems.append(
                    "{}: отказ на вопрос, где факт есть в корпусе {}".format(name, meta["id"])
                )
            if meta["family"] in ("answer", "refuse") and meta.get("reference"):
                # Two readers, because `build` uses two: an answer may draw on the prior block
                # (the fact is on screen somewhere), while a refusal claims the window is dry
                # and only the tool results speak to that.
                source = window_side if meta["family"] == "refuse" else text
                got = fact_in(source, meta["reference"])
                if meta["family"] == "answer" and not got:
                    problems.append("{}: ответ без факта в промпте {}".format(name, meta["id"]))
                if meta["family"] == "refuse" and got:
                    problems.append("{}: отказ при факте в промпте {}".format(name, meta["id"]))
            if meta["family"] == "answer":
                seen_ids = set(CITE.findall(text))
                cited = set(CITE.findall(str(target.get("content") or "")))
                if not cited:
                    problems.append("{}: ответ без цитаты {}".format(name, meta["id"]))
                elif not cited & seen_ids:
                    # An answer must cite a fragment the prompt actually showed, or the model
                    # learns to invent ids that the grounding check will reject at serving time.
                    problems.append("{}: цитата не из промпта {}".format(name, meta["id"]))

    train_docs = {row["meta"].get("document_id") for row in rows["train.jsonl"]}
    val_docs = {row["meta"].get("document_id") for row in rows["val.jsonl"]}
    leaked = (train_docs & val_docs) - {""}
    if leaked:
        problems.append(f"документы в двух сплитах: {len(leaked)}")

    for name, items in rows.items():
        seen = Counter(
            fingerprint({"prompt": row["prompt"], "completion": row["completion"]})
            for row in items
            if not row["meta"].get("mix_copy")
        )
        dup = sum(count - 1 for count in seen.values() if count > 1)
        if dup:
            # Only unmarked copies count: an accidental repeat is a bug, a `mix_copy` is the
            # mix doing its job and the count is in the report.
            problems.append(f"{name}: дублей {dup}")
    if args.replay:
        problems.extend(replay(rows["train.jsonl"], args))
    if getattr(args, "render", False):
        problems.extend(render(template_arg=getattr(args, "template", ""), rows=rows))

    audit_problems, audit_stats = audit(rows, args)
    problems.extend(audit_problems)

    length_report: dict[str, Any] = {}
    if getattr(args, "tokens", False) and every:
        lengths = token_lengths(every)
        cover = sum(1 for size in lengths if size <= args.max_len) / len(lengths)
        length_report = {
            "p50": _pct(lengths, 0.50),
            "p90": _pct(lengths, 0.90),
            "max": max(lengths),
            "window": args.max_len,
            "cover": round(cover, 4),
        }
        if cover < args.min_cover:
            # A row longer than the SFT window is silently truncated by the packer, and the
            # lesson it carries is cut, not shortened: the window must cover the set.
            problems.append(
                f"длина: под окном {args.max_len} только {cover:.1%} строк (< {args.min_cover:.0%})"
            )

    report = {
        "train": len(rows["train.jsonl"]),
        "val": len(rows["val.jsonl"]),
        "families": {name: dict(counter) for name, counter in stats.items()},
        "document_overlap": len(leaked),
        "distinct_bases": len({split_system(system_text(row))[0] for row in every}),
        "distinct_prior_lists": len(
            {tuple(sorted(prior_chunk_ids(system_text(row)))) for row in every}
        ),
        "shares": shares([row for row in rows["train.jsonl"]]),
        "mix_copies": sum(1 for row in every if row["meta"].get("mix_copy")),
        "index_hashes": sorted({str(row["meta"].get("index_hash") or "") for row in every}),
        "tokens": length_report,
        "audit": audit_stats,
        "prior_ids_cover_window": sum(
            1
            for row in every
            if window_chunk_ids(row["prompt"]) <= prior_chunk_ids(system_text(row))
        ),
        "problems": problems[: args.max_report],
        "problem_count": len(problems),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if problems else 0


# ------------------------------------------------------------------ the audit


def tool_ids(row: dict[str, Any]) -> tuple[list[str], set[str]]:
    """The ids the assistant claimed and the ids its tool results answer."""
    claimed: list[str] = []
    answered: set[str] = set()
    for message in row["prompt"]:
        if message.get("role") == "assistant":
            claimed.extend(str(call.get("id") or "") for call in message.get("tool_calls") or [])
        elif message.get("role") == "tool":
            answered.add(str(message.get("tool_call_id") or ""))
    return claimed, answered


# The deployed plugin swaps the last turn for this sentence when the step budget runs out
# (`FORCED_FINAL_PROMPT`). Rows cut after it are real deployment states, but they teach a
# policy under pressure, so the audit counts them instead of hiding them.
LAST_TURN_MARK = "Инструменты больше недоступны"


def window_text(prompt: list[dict[str, Any]]) -> str:
    """Only what the searches returned: the fragments, without the question or the prior ids."""
    return "\n".join(
        str(message.get("content") or "") for message in prompt if message.get("role") == "tool"
    )


def search_schema(tools: Any) -> dict[str, Any] | None:
    """The deployed tool list is part of the prompt; a row without it renders a different one."""
    for entry in tools or []:
        function = entry.get("function") if isinstance(entry, dict) else None
        if isinstance(function, dict) and function.get("name") == "search_documents":
            return function
    return None


def is_denial(body: str) -> bool:
    """Would the deployed pass read this body as a refusal?

    Two readers matter: the `ОТКАЗ:`/`Отказ —` marker (`refusal`), and - in a second pass with
    prior fragments - the opening denial (`opens_with_denial`), which turns a quoted chunk next
    to "в документах нет" into `refused=True`. A row has to satisfy the same reader it will meet.
    """
    if _refusal is not None:
        return _refusal(body) is not None or bool(_opens_with_denial(body))
    return bool(DENIAL.match(body.lstrip()))


def visible_ids(row: dict[str, Any]) -> set[str]:
    """Every fragment id the model can point at: the system prompt's prior, turns and tools."""
    return set(CITE.findall(prompt_text(row)))


def cites_unseen_fragment(row: dict[str, Any], body: str) -> bool:
    """True when the answer points at an id no message of the prompt shows.

    The collection model invents them. A fresh trace answered "на какой год утверждён отчёт"
    with "задолженность по НДПИ ... [8df995a3ce9bb169]", and that id appears in no message of
    the transcript at all: the number is real, the id was made up. Training the completion
    teaches the invention, and the deployed pass resolves the id to some chunk the model never
    read - a confident answer with a citation that proves nothing.
    """
    return bool(set(CITE.findall(body)) - visible_ids(row))


def audit(
    rows: dict[str, list[dict[str, Any]]], args: argparse.Namespace
) -> tuple[list[str], dict[str, Any]]:
    """Everything the trainer cannot see: the calls, the ids, the window, the coverage.

    `check` above proves the row is the deployment's shape. This one proves the row is a
    usable lesson: a tool result answers the call it claims to answer, a search asks for
    something, an answer cites a fragment that is actually in the prompt, a refusal is not
    one the deployed pass would flip into an answer, and every question of the pool is
    taught at least once.
    """
    problems: list[str] = []
    every = [row for items in rows.values() for row in items]
    stats: dict[str, Any] = {
        "tool_calls": 0,
        "answers": 0,
        "citations": 0,
        "max_citations": 0,
        "over_citation_rows": 0,
        "forced_final": 0,
        "duplicate_ids": 0,
        "empty_queries": 0,
    }
    seen_ids: Counter[str] = Counter()
    for name, items in rows.items():
        for row in items:
            meta = row["meta"]
            seen_ids[str(meta.get("id"))] += 1
            claims, answers = tool_ids(row)
            if len(set(claims)) != len(claims) or "" in claims:
                problems.append(f"{name}: повтор или пустой id вызова у {meta['id']}")
            for call_id in answers:
                if call_id not in claims:
                    # A tool result nobody called is context the model cannot attribute,
                    # and the template renders it as an untagged observation.
                    problems.append(f"{name}: результат без вызова ({call_id}) у {meta['id']}")
            target = row["completion"][0]
            for call in target.get("tool_calls") or []:
                stats["tool_calls"] += 1
                function = call.get("function") or {}
                if function.get("name") != "search_documents":
                    problems.append(
                        f"{name}: {meta['id']} зовёт не тот тул: {function.get('name')!r}"
                    )
                queries = (function.get("arguments") or {}).get("queries")
                if not isinstance(queries, list) or not queries:
                    problems.append(f"{name}: {meta['id']} ищет пустой список запросов")
                elif all(not str(query).strip() for query in queries):
                    stats["empty_queries"] += 1
                    problems.append(f"{name}: {meta['id']} ищет пустыми строками")
            kwargs = row.get("chat_template_kwargs") or {}
            if kwargs.get("enable_thinking") is not False:
                # Every trace was collected with thinking off; a row that renders with
                # thinking on teaches a different prompt than the one it was cut from.
                problems.append(f"{name}: {meta['id']} без enable_thinking=False")
            if search_schema(row.get("tools")) is None:
                problems.append(f"{name}: {meta['id']} без схемы search_documents")
            body = str(target.get("content") or "")
            if not body.strip() and not target.get("tool_calls"):
                problems.append(f"{name}: {meta['id']} пустая цель")
            cited = CITE.findall(body)
            if cited:
                stats["citations"] += 1
            stats["max_citations"] = max(stats["max_citations"], len(cited))
            if len(cited) > 5:
                # `citations[:opts.max_citations]` keeps the text and trims only what
                # verification sees, so this is noise to count, not a reason to reject.
                stats["over_citation_rows"] += 1
            if meta.get("family") == "answer":
                stats["answers"] += 1
                if not cited:
                    problems.append(f"{name}: {meta['id']} ответ без цитаты")
                elif not set(cited) <= visible_ids(row):
                    problems.append(f"{name}: {meta['id']} цитирует фрагмент вне промпта")
            if body.strip() == EMPTY_ANSWER:
                problems.append(f"{name}: {meta['id']} цель - заглушка пайплайна")
            denial = is_denial(body)
            if meta.get("family") == "refuse":
                if cited:
                    problems.append(f"{name}: {meta['id']} отказ с цитатой")
                if not denial:
                    # The deployed pass reads a refusal by its marker; a body without one is
                    # an answer for the pipeline and a refusal for the dataset.
                    problems.append(f"{name}: {meta['id']} отказ, который деплой не узнает")
            elif denial:
                problems.append(f"{name}: {meta['id']} не-отказ открывается отказом")
            if LAST_TURN_MARK in str(row["prompt"][-1].get("content") or ""):
                stats["forced_final"] += 1
            if not 0 <= int(meta.get("searches_in_trace") or 0) <= 4:
                problems.append(f"{name}: {meta['id']} поисков вне лимита шагов")

    duplicated = {meta_id: count for meta_id, count in seen_ids.items() if count > 1}
    if duplicated:
        stats["duplicate_ids"] = len(duplicated)
        problems.append(f"id, встречающиеся дважды: {len(duplicated)}")

    def keys(items: list[dict[str, Any]]) -> set[str]:
        return {fingerprint({"prompt": r["prompt"], "completion": r["completion"]}) for r in items}

    leak = keys(rows["train.jsonl"]) & keys(rows["val.jsonl"])
    if leak:
        problems.append(f"одна и та же строка в train и val: {len(leak)}")

    min_val = int(getattr(args, "min_val", 0) or 0)
    if min_val and len(rows["val.jsonl"]) < min_val:
        problems.append(f"val: {len(rows['val.jsonl'])} строк (< {min_val}); замер будет шумом")
    val_families = {row["meta"]["family"] for row in rows["val.jsonl"]}
    min_families = int(getattr(args, "min_val_families", 0) or 0)
    if rows["val.jsonl"] and len(val_families) < min_families:
        problems.append(
            f"val: семьи {sorted(val_families)} (< {min_families}); "
            "замер не увидит решения, которого нет в val"
        )

    covered: set[str] = set()
    pool_total = 0
    pool_path = str(getattr(args, "pool", "") or "")
    if pool_path:
        pool = read_rows(Path(pool_path).expanduser())
        pool_questions = {
            norm(str(item.get("query") or item.get("question") or "")) for item in pool
        } - {""}
        pool_total = len(pool_questions)
        asked = {norm(str(row["meta"].get("query") or "")) for row in every}
        covered = asked & pool_questions
        share = len(covered) / pool_total if pool_total else 1.0
        stats["coverage"] = round(share, 4)
        stats["pool_total"] = pool_total
        stats["covered"] = len(covered)
        min_coverage = float(getattr(args, "min_coverage", 1.0) or 0.0)
        if share < min_coverage:
            missing = sorted(pool_questions - asked)[:5]
            problems.append(
                f"покрытие пула {len(covered)}/{pool_total} = {share:.1%} "
                f"(< {min_coverage:.0%}); нет: {missing}"
            )
    stats["train"] = len(rows["train.jsonl"])
    stats["val"] = len(rows["val.jsonl"])
    return problems, stats


def render(template_arg: str, rows: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Apply the real LFM3 chat template to every row.

    `check` validated the stored shape and was still green on 711 rows that the template
    refuses: earlier tool calls in a prompt kept their arguments as JSON text and the template
    raises `Tool call arguments must be a mapping` on that form. Only rendering finds it, and
    left unfound it costs the first hour of the GPU session.
    """
    import deep_render_check as rc  # same directory; needs `--with jinja2`

    template = rc.renderer(Path(template_arg).expanduser() if template_arg else rc.template_path())
    issues: list[str] = []
    for name, items in rows.items():
        for row in items:
            kwargs = row.get("chat_template_kwargs") or {}
            tools = row.get("tools")
            try:
                prompt = rc.render(template, row["prompt"], tools, kwargs)
                full = rc.render(template, [*row["prompt"], *row["completion"]], tools, kwargs)
            except Exception as exc:  # the template is the authority, its word is the message
                issues.append(
                    "{}: {} не рендерится: {}: {}".format(
                        name, row["meta"]["id"], type(exc).__name__, str(exc).strip()[:120]
                    )
                )
                continue
            if not full.startswith(prompt):
                issues.append("{}: {} рендер не сохраняет префикс".format(name, row["meta"]["id"]))
            elif len(full) <= len(prompt):
                issues.append("{}: цель {} рендерится в пустоту".format(name, row["meta"]["id"]))
    return issues


def token_lengths(rows: list[dict[str, Any]]) -> list[int]:
    """Tokens per row as the trainer counts them: the real template, the real tokenizer.

    Measured on anything but the rendered string plus the LFM3 tokenizer it is an estimate,
    and the window picked from an estimate is the window that truncates the longest rows.
    """
    import deep_render_check as rc  # same directory

    template = rc.renderer(rc.template_path())
    counter = _counter()
    out: list[int] = []
    for row in rows:
        text = rc.render(
            template,
            [*row["prompt"], *row["completion"]],
            row.get("tools"),
            row.get("chat_template_kwargs") or {},
        )
        out.append(len(counter.encode(text, add_special_tokens=False).ids))
    return out


def _counter() -> Any:
    """The LFM3 tokenizer from the local hub snapshot (a `tokenizers` dep, not transformers)."""
    import tokenizers  # only `check --tokens` needs it

    snapshots = sorted(
        glob.glob(
            str(
                Path.home()
                / ".cache/huggingface/hub/models--LiquidAI--LFM3-1.7B/snapshots/*/tokenizer.json"
            )
        )
    )
    if not snapshots:
        raise SystemExit("нет tokenizer.json LFM3 в кеше хаба (нужен для --tokens)")
    return tokenizers.Tokenizer.from_file(snapshots[-1])


def _pct(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def replay(items: list[dict[str, Any]], args: argparse.Namespace) -> list[str]:
    """Prove the stored hits are the hits the stand returns today.

    A prompt is a snapshot of a search: if the index or the embedder moved, the row teaches an
    answer to a window the model will never see. The check re-runs the same query and compares
    the chunk ids of the first search with the ids in the row's tool result.
    """
    import asyncio

    from ocrrag_core import load_spec
    from ocrrag_core.pipeline import Pipeline
    from ocrrag_core.registry import build_registry

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packages" / "core" / "src"))
    spec = load_spec(Path(args.spec).expanduser())

    async def run() -> list[str]:
        pipeline = await Pipeline.build(spec, build_registry(smoke=False))
        issues: list[str] = []
        try:
            sample = items[: args.replay]
            for row in sample:
                query = row["meta"]["query"]
                tool = next((m for m in row["prompt"] if m["role"] == "tool"), None)
                if tool is None:
                    continue
                stored = set(
                    __import__("re").findall(r"\[([0-9a-f]{16})\]", str(tool.get("content")))
                )
                hits = await pipeline.retrieve(query, k=spec.options.retrieve.k)
                live = {hit.chunk.id for hit in hits}
                missing = stored - live
                if missing:
                    issues.append(
                        "replay: {} потерял {} id ({})".format(
                            row["meta"]["id"], len(missing), ",".join(sorted(missing))[:60]
                        )
                    )
        finally:
            await pipeline.aclose()
        return issues

    return asyncio.run(run())


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="deep_v2_rows", description=__doc__.splitlines()[0])
    commands = root.add_subparsers(dest="command", required=True)

    build_cmd = commands.add_parser("build", help="traces -> rows + report")
    build_cmd.add_argument("--traces", action="append", default=[])
    build_cmd.add_argument("--out", default=str(STATE / "sft" / "dataset" / "deep-v2"))
    build_cmd.add_argument("--val-share", type=float, default=0.04)
    build_cmd.add_argument(
        "--repeat",
        default="",
        help="повторы семей в train: refuse=4,second-search=3 (без повтора - как есть)",
    )
    build_cmd.add_argument("--seed", type=int, default=7, help="порядок копий при --repeat")
    build_cmd.add_argument("--max-rows", type=int, default=0, help="потолок train после повторов")
    build_cmd.add_argument(
        "--allow-bare",
        action="store_true",
        help="keep traces with no prior turn (not the deployed shape)",
    )
    build_cmd.set_defaults(func=build)

    check_cmd = commands.add_parser("check", help="assert the rows are what they claim")
    check_cmd.add_argument("--dir", default=str(STATE / "sft" / "dataset" / "deep-v2"))
    check_cmd.add_argument("--spec", default="")
    check_cmd.add_argument("--replay", type=int, default=0)
    check_cmd.add_argument(
        "--render",
        action="store_true",
        help="прогнать каждую строку через чат-шаблон LFM3 (нужен --with jinja2)",
    )
    check_cmd.add_argument("--template", default="", help="свой chat_template.jinja")
    check_cmd.add_argument(
        "--tokens",
        action="store_true",
        help="длины строк в токенах LFM3 (нужен --with tokenizers)",
    )
    check_cmd.add_argument(
        "--pool",
        default="",
        help="вопросы, которые обязаны быть покрыты (по умолчанию deep-rows.jsonl)",
    )
    check_cmd.add_argument("--min-coverage", type=float, default=1.0)
    check_cmd.add_argument("--min-val", type=int, default=30)
    check_cmd.add_argument("--min-val-families", type=int, default=4)
    check_cmd.add_argument("--max-len", type=int, default=12288, help="окно SFT для --tokens")
    check_cmd.add_argument("--min-cover", type=float, default=0.98)
    check_cmd.add_argument("--max-report", type=int, default=20)
    check_cmd.set_defaults(func=check)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "build" and not args.traces:
        args.traces = [str(TRACE_DIR / "deep-only-*.jsonl"), str(TRACE_DIR / "deep-fresh-*.jsonl")]
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
