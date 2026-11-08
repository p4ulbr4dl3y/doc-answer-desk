"""Run the deep agent end to end and score what a reader would see.

`deep_eval.py` samples a fixed teacher prompt: it answers "does this policy have signal", not
"is this policy good". The served product is a loop - a question, maybe a search, maybe another,
then an answer or an honest refusal - and a model that scores well on the teacher's turns can
still loop forever, refuse after one look or cite a chunk it never opened.

So this script drives the loop the way the plugin does: the same system prompt from the recorded
row, the same tool, the same observations from the live environment, the same ceilings
(`max_steps` 4, `max_tool_calls` 6). Every search goes through `deep_env_client`, which is the
same door the reward uses, so the number here and the number in training cannot drift apart.

Scoring is stratified by what the question allows, not by the source variant:

  * `fact_elsewhere=True` - the corpus holds the fact, the plain answerer missed it: the agent
    must find it and cite a chunk it was shown. Refusing here is the expensive error.
  * `fact_elsewhere=False` - the plain pass's window did not hold the fact in any chunk but the
    question's own. This is **not** "the corpus has nothing": every question in these sets was
    generated from a chunk, so its reference is in the index by construction (measured 7 November:
    the loose matcher found the reference in the source chunk for 22 of 22 such rows). Refusing
    here is neither right nor wrong, so it is not scored - the row is a control.
  * `meta.unanswerable=True` - the question was asked of a corpus the document was removed from.
    Only these rows say what an honest give-up is worth.

One row per question, appended to `--out` and skipped on re-run, and the run fails if fewer
questions were answered than asked - a partial run once printed "19 of 108" as a result.

    python labs/deep_rollout_eval.py --rows ~/.cache/ocrrag/sft/dataset/deep-v1/val.jsonl \
        --model LiquidAI/LFM3-1.7B --adapter out/sft --url http://127.0.0.1:9101 \
        --token-file ~/.cache/ocrrag/deep-trace/env.token --out /tmp/eval/sft.jsonl
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
import uuid

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_fact import cited_fragment_holds_fact, fact_in  # noqa: E402
from deep_reward import CITATION, Turn, is_refusal, score  # noqa: E402
from facts import figures_outside, number_recall  # noqa: E402
from ocrrag_plugin_answerer_agent.tools import FINISH_TOOL_NAME  # noqa: E402

# The plugin's own words, so the stand does not paraphrase the instruction the product sends.
FORCED_FINAL_PROMPT = (
    "Инструменты больше недоступны. Ответь по уже найденным фрагментам; "
    "если фактов нет, скажи, что ответа нет."
)
TOOL_CALL = re.compile(r"<tool_call>(.*?)</tool_call>", re.S)
FUNCTION = re.compile(r"<function=([^>\s]+)>")
PARAMETER = re.compile(r"<parameter=([^>\s]+)>(.*?)(?=</parameter>|</function>|$)", re.S)
SYSTEM = "system"


def parse_call(text: str) -> dict | None:
    """LFM3's XML, read the way the served stack reads it: name plus arguments."""
    block = TOOL_CALL.search(text or "")
    if not block:
        return None
    body = block.group(1)
    name = FUNCTION.search(body)
    if not name:
        return None
    arguments = {key.strip(): value.strip() for key, value in PARAMETER.findall(body)}
    return {"name": name.group(1).strip(), "arguments": arguments}


def found_flag(arguments: object) -> bool | None:
    """`finish_search({"found": true})`, read the way `answers.parse_finish` reads it.

    llama-server parses the parameter as a bool, a client that copied the schema may hand over the
    string. Anything else is not a decision: the served plugin does not end the loop on a call it
    cannot read, and a stand that ends on it prints a stop the product never makes.
    """
    raw = arguments.get("found") if isinstance(arguments, dict) else arguments
    if isinstance(raw, bool):
        return raw
    text = str(raw if raw is not None else "").strip().lower()
    if text in ("true", "1", "да"):
        return True
    if text in ("false", "0", "нет"):
        return False
    return None


def queries_of(call: dict) -> list[str]:
    """The schema takes a list; a model writes it as one query per line or as a JSON array."""
    raw = call["arguments"].get("queries") or ""
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    text = str(raw).strip()
    if text.startswith("["):
        # LFM3 copies the schema literally often enough that the XML parser hands over the array
        # as text; splitting it on newlines would search for the literal string `["a", "b"]`.
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    return [line.strip() for line in text.split("\n") if line.strip()]


def arguments_of(call: dict) -> dict:
    """The arguments a call carries, by tool: the searcher has one boolean, the answerer a list."""
    if call["name"] == FINISH_TOOL_NAME:
        return {"found": found_flag(call["arguments"].get("found"))}
    return {"queries": queries_of(call)}


class HfPolicy:
    """A model in this process: the adapter is compared before it is merged and quantised."""

    def __init__(
        self, model: str, adapter: str | None, *, max_new: int, temperature: float
    ) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        # `trust_remote_code=True` is a deliberate exception to the project's rule, and it is
        # measured, not assumed: transformers 5.22.2 has no `models.lfm3` and no `lfm3` in
        # `CONFIG_MAPPING`, so LFM3 only loads through the code the model repo ships.
        self.tokenizer = AutoTokenizer.from_pretrained(
            model, trust_remote_code=True, padding_side="left"
        )
        # The comparison runs on whatever is under it: a T4 in the lab, a laptop when the model is
        # already merged. fp16 on CUDA, fp32 elsewhere - `device_map={"": 0}` with no GPU is the
        # kind of error that only shows up after a model download.
        device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = AutoModelForCausalLM.from_pretrained(
            model,
            dtype=torch.float16 if device == "cuda" else torch.float32,
            device_map={"": device},
            trust_remote_code=True,
        )
        if adapter:
            from peft import PeftModel

            self.model = PeftModel.from_pretrained(self.model, adapter)
        self.model.eval()
        self.max_new = max_new
        self.temperature = temperature

    def reply(self, messages: list[dict], tools: list[dict] | None, kwargs: dict) -> dict:
        text = self.tokenizer.apply_chat_template(
            messages, tools=tools, add_generation_prompt=True, tokenize=False, **kwargs
        )
        encoded = self.tokenizer(text, add_special_tokens=False, return_tensors="pt")
        encoded = {key: value.to(self.model.device) for key, value in encoded.items()}
        with self.torch.no_grad():
            out = self.model.generate(
                **encoded,
                max_new_tokens=self.max_new,
                do_sample=self.temperature > 0,
                temperature=max(self.temperature, 1e-5),
                top_p=1.0,
                top_k=0,
                pad_token_id=self.tokenizer.eos_token_id,
            )
        body = self.tokenizer.decode(
            out[0][encoded["input_ids"].shape[1] :], skip_special_tokens=True
        )
        call = parse_call(body)
        if call is None:
            return {"role": "assistant", "content": body}
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call-{uuid.uuid4()}",
                    "type": "function",
                    "function": {"name": call["name"], "arguments": arguments_of(call)},
                }
            ],
        }


def _arguments(raw: object) -> dict:
    """llama-server hands arguments as a JSON string; a client hands them as a dict."""
    if isinstance(raw, str):
        return json.loads(raw)
    return dict(raw or {})


class ServerPolicy:
    """The shipped artefact: llama-server parses the call itself, so the loop sees the real one."""

    def __init__(self, endpoint: str, *, max_new: int, temperature: float) -> None:
        self.endpoint = endpoint.rstrip("/")
        if not self.endpoint.endswith("/v1"):
            self.endpoint += "/v1"
        self.max_new = max_new
        self.temperature = temperature

    def reply(self, messages: list[dict], tools: list[dict] | None, kwargs: dict) -> dict:
        body = {
            "messages": messages,
            "max_tokens": self.max_new,
            "temperature": self.temperature,
            "top_p": 1.0,
            "chat_template_kwargs": kwargs,
        }
        if tools:
            body["tools"] = tools
        request = urllib.request.Request(
            f"{self.endpoint}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=900) as response:
                payload = json.loads(response.read())
        except urllib.error.HTTPError as error:
            # A bare "HTTP Error 500" cost a re-run: the server says what was wrong in the body,
            # and the stand reports the row instead of guessing at the cause.
            detail = (error.read() or b"").decode("utf-8", "replace")[:400]
            raise RuntimeError(f"HTTP {error.code}: {detail}") from error
        choice = payload["choices"][0]
        message = choice["message"]
        truncated = choice.get("finish_reason") == "length"
        calls = message.get("tool_calls") or []
        if not calls:
            return {
                "role": "assistant",
                "content": message.get("content") or "",
                "truncated": truncated,
            }
        return {
            "role": "assistant",
            "content": None,
            "truncated": truncated,
            "tool_calls": [
                {
                    "id": call.get("id") or f"call-{uuid.uuid4()}",
                    "type": "function",
                    "function": {
                        "name": call["function"]["name"],
                        "arguments": _arguments(call["function"]["arguments"]),
                    },
                }
                for call in calls
            ],
        }


def completed_ids(path: pathlib.Path) -> set[str]:
    """The rows that are paid for and banked - an errored row is neither.

    Resuming used to read every line of `--out`, errors included. That turned the harness into a
    liar: on 7 November the embeddings server on :8098 was down, 28 of 44 rows failed with
    `TransientError`, and a re-run skipped all of them because their ids were "done" - it would
    have reported sixteen questions and called it a stand. Current files carry `id`; older ones
    do not, so the question text stands in.
    """
    done: set[str] = set()
    if not path.exists():
        return done
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("error"):
            continue
        done.add(str(row.get("id") or row.get("query") or ""))
    done.discard("")
    return done


QUESTION = re.compile(r"^Вопрос:\s*(.+?)\s*$", re.MULTILINE)


def answerable_of(row: dict) -> bool:
    """Whether the answer was in the window this row handed the model - so refusing it was wrong.

    The row's own `variant` answers that: `positive` means the window holds the answer, `refusal`
    means it does not, and both plain and folded sets spell it that way. The flags are a *fallback*
    for a bare searcher-set row, where `variant` says something else (`search`/`stop`/`give-up` is
    what the corpus holds and what the searcher was given, not what the answerer was handed):

      search    `fact_elsewhere=True`   the fact is elsewhere in the corpus, one search away
      stop      `fact_in_prompt=True`   the fact is already in hand - the searcher stopped, rightly
      give-up   `unanswerable=True`     the world was built without the document

    Reading `fact_elsewhere` alone as answerability cost both folds their control rows: a `stop`
    row has `fact_elsewhere=False`, so the window it was handed held its answer while the report
    called its answers false and its refusals correct - 22 rows in the v2 fold, 15 in the v1 one.
    """
    variant = str(row.get("variant") or "")
    if variant in {"positive", "refusal"}:
        return variant == "positive"
    if bool(row.get("unanswerable")):
        return False
    return (
        bool(row.get("fact_elsewhere"))
        or bool(row.get("fact_in_prompt"))
        or bool(row.get("fact_in_window"))
    )


def question_of(row: dict) -> str:
    """The question a row asks, however the row spells it.

    The plain export never carried `meta.query`: its question lives in the user message as
    `Вопрос: ...`. A loader that trusted `meta.query` alone dropped all 154 rows of the plain
    validation set and reported `questions 0` - a zero-row run that looked like a result.

    Only the user message is read, because the plain prompt *teaches by example* and its examples
    are questions: `Вопрос: какой штраф за просрочку аренды? -> ...`. Scanning every message in
    order returned that tutorial line for all 346 rows of the SFT export, `first_rows` then kept
    one row out of 346, and the stand measured a single question while reporting a finished run - a
    cheaper failure to make than the one above and harder to see.
    """
    meta = row.get("meta") or {}
    for key in ("query", "question"):
        value = str(meta.get(key) or "").strip()
        if value and value != "...":
            return value
    for message in row.get("prompt") or []:
        if message.get("role") != "user":
            continue
        found = QUESTION.search(str(message.get("content") or ""))
        if found and found.group(1).strip() not in ("", "..."):
            return found.group(1).strip()
    return ""


def rows_all(path: pathlib.Path) -> list[dict]:
    """Every row, in file order: a plain set has several rows per question, one per variant."""
    out: list[dict] = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not question_of(row) or not (row.get("meta") or {}).get("reference"):
            continue
        out.append(row)
    return out


def guard_rows(rows: list[dict]) -> None:
    """An empty selection is not a clean run: it is a loader bug wearing a report."""
    if not rows:
        print("ПУСТО: ни одной строки с вопросом и эталоном", flush=True)
        raise SystemExit(1)


def guard_thinking(rows: list[dict], *, allow: bool) -> None:
    """A row without `enable_thinking=False` runs the wrong experiment, not a worse one.

    LFM3's template turns thinking ON when the key is absent, and the answerer serves with it
    OFF. A TRL export without `chat_template_kwargs` therefore spends the whole `--max-new`
    budget on reasoning and returns an empty answer: the first plain-v9 stand read 9 empty
    rows out of 35 (`finish_reason=length`) before anyone read the prompt instead of the model.
    """
    if allow:
        return
    offenders = [
        row
        for row in rows
        if (row.get("chat_template_kwargs") or {}).get("enable_thinking") is not False
    ]
    if not offenders:
        return
    first = offenders[0]
    name = (first.get("meta") or {}).get("id") or question_of(first)[:60]
    print(
        f"ДРУГОЙ РЕЖИМ: {len(offenders)} из {len(rows)} строк без enable_thinking=False "
        f"(первая: {name!r}). Шаблон LFM3 включит thinking, ответ придёт пустым. "
        "Починить экспорт (chat_template_kwargs) или передать --allow-thinking",
        flush=True,
    )
    raise SystemExit(1)


def first_rows(path: pathlib.Path) -> list[dict]:
    """One row per question - the shortest one, which is the question before any search.

    The order is the file's order, not the length's: sorting by length hid the fact that a run
    can be cut short, and a run that stops after sixty rows should have spent them on the
    questions whose facts the corpus holds, not on the ones every model refuses anyway.
    """
    by_query: dict[str, tuple[int, int, dict]] = {}
    position = 0
    total = 0
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        total += 1
        row = json.loads(line)
        position += 1
        query = question_of(row)
        if not query or not (row.get("meta") or {}).get("reference"):
            continue
        length = sum(len(str(message.get("content") or "")) for message in row["prompt"])
        if query not in by_query or length < by_query[query][0]:
            by_query[query] = (length, position, row)
    guard_selection(path, total, len(by_query))
    return [row for _, _, row in sorted(by_query.values(), key=lambda item: item[1])]


def guard_selection(path: pathlib.Path, total: int, kept: int) -> None:
    """A file of many rows that yields one question is a loader bug, not a small set.

    The count is the only thing that can tell the two apart: `first_rows` legitimately collapses
    rows that repeat a question (362 rows of the plain validation set keep 351), so a ratio is
    reported and only the unambiguous case - one question out of many rows - stops the run. A
    stand that measures one row and prints a full report is the failure this file exists to make
    impossible, and it has happened once already, quietly.
    """
    if total >= 8 and kept == 1:
        print(
            f"ОДИН ВОПРОС из {total} строк ({path}): вопрос извлекается не из user-сообщения, "
            "а из примера в системном или ином сообщении - см. question_of. "
            "Стенд измерил бы одну строку и отчитался как за полный прогон",
            flush=True,
        )
        raise SystemExit(1)
    if total >= 8 and kept * 4 < total:
        print(
            f"подозрение: {total} строк -> {kept} вопросов ({path}). Если строки действительно "
            "повторяют вопрос, это нормально; если нет - вопрос читается не из user-сообщения",
            flush=True,
        )


def run_one(
    policy, env, row: dict, *, max_steps: int, max_tool_calls: int, mode: str = "answer"
) -> dict:
    meta = row.get("meta") or {}
    # The question feeds `number_recall` and `figures_outside`: both subtract the figures the
    # question
    # already stated, because quoting the year of "какая ставка в августе 2023?" back is not recall.
    # Reading only `meta.query` handed a plain row the empty string, so every number in the question
    # counted as the answer's own - a recall that read low and a fabrication count that read high,
    # on the sets whose question is spelled in the user message rather than in meta.
    query = question_of(row)
    reference = str(meta.get("reference") or "")
    tools = row.get("tools")
    kwargs = row.get("chat_template_kwargs") or {}
    messages = [
        dict(message) for message in row["prompt"] if message.get("role") in (SYSTEM, "user")
    ]
    if len(messages) < 2:
        messages = [dict(message) for message in row["prompt"][:2]]

    started = time.monotonic()
    seen: frozenset[str] = frozenset(CITATION.findall(json.dumps(messages, ensure_ascii=False)))
    calls = duplicates = malformed = 0
    truncated = False
    steps = 0
    handoff: str | None = None
    turns: list[dict] = []
    while steps < max_steps:
        steps += 1
        try:
            reply = policy.reply(messages, tools, kwargs)
        except Exception as error:  # a dead server must be reported, not hidden
            return {"query": query, "error": f"{type(error).__name__}: {error}", "turns": turns}
        calls_in_reply = reply.get("tool_calls") or []
        if not calls_in_reply:
            truncated = bool(reply.get("truncated"))
            text = reply.get("content") or ""
            messages.append(reply)
            turns.append({"kind": "final" if not is_refusal(text) else "refusal", "text": text})
            break
        if calls >= max_tool_calls:
            turns.append({"kind": "budget", "text": ""})
            break
        messages.append(reply)
        stopped = False
        for call in calls_in_reply:
            arguments = call["function"]["arguments"]
            if mode == "search" and call["function"]["name"] == FINISH_TOOL_NAME:
                # The searcher ends the turn by saying whether it found the fact, and the plugin
                # stops there: no second chat call, no composed answer. A call the server could
                # not read is not a decision, so the loop keeps going and the row says `malformed`.
                found = found_flag(arguments)
                if found is None:
                    malformed += 1
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": "Некорректный вызов: нужен один параметр found "
                            "(true/false).",
                        }
                    )
                    continue
                handoff = "found" if found else "not-found"
                turns.append({"kind": "handoff", "found": found})
                stopped = True
                break
            queries = arguments.get("queries") if isinstance(arguments, dict) else None
            queries = queries if isinstance(queries, list) else [str(queries or "")]
            queries = [str(item).strip() for item in queries if str(item).strip()]
            if call["function"]["name"] != "search_documents" or not queries:
                malformed += 1
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": "Некорректный вызов: нужен инструмент search_documents "
                        "с непустым queries.",
                    }
                )
                continue
            try:
                observed = env.call(queries, seen_ids=sorted(seen), anchor=query)
            except Exception as error:  # a search that dies must not erase the run
                return {
                    "query": query,
                    "error": f"{type(error).__name__}: {error}",
                    "turns": turns,
                }
            calls += 1
            duplicates += int(observed.duplicate)
            seen = seen | frozenset(observed.ids)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": observed.text})
            turns.append({"kind": "tool_call", "queries": queries, "observation": observed.text})
        if stopped:
            break
        if calls >= max_tool_calls:
            break
    forced = False
    final = next((turn for turn in reversed(turns) if turn["kind"] in ("final", "refusal")), None)
    if mode == "search" and handoff is None and final is not None:
        # A searcher that wrote prose instead of calling the tool still ended its turn; the reason
        # is `text`, because the product hands over whatever window it has and the plain answerer
        # reads it - inventing a `found` side here would put a label on silence.
        handoff = "text"
    if mode == "search" and handoff is None:
        handoff = "budget" if calls >= max_tool_calls else "steps"
    if mode != "search" and final is None:
        # The served loop never ends on a tool call: when the steps run out it appends the
        # plugin's own `FORCED_FINAL_PROMPT` and asks once more with no tools, so the user always
        # gets an answer or an honest refusal. A stand that just stops reports "no answer", which
        # is not an outcome production can produce, and it branded a quarter of the rows as
        # missing when the deployed stack would have closed them.
        forced = True
        try:
            reply = policy.reply(
                [*messages, {"role": "user", "content": FORCED_FINAL_PROMPT}], None, kwargs
            )
        except Exception as error:
            return {"query": query, "error": f"{type(error).__name__}: {error}", "turns": turns}
        text = reply.get("content") or ""
        if reply.get("tool_calls"):
            # Tools are off, so a call now is not a decision - it is the model failing to answer.
            text = ""
        turns.append({"kind": "final" if not is_refusal(text) else "refusal", "text": text})
        messages.append({"role": "assistant", "content": text})
        # The forced turn is the turn that counts; leaving `final` at None would score an empty
        # answer and report the row as not refused, hiding the very answer it just bought.
        final = turns[-1]
    seconds = time.monotonic() - started
    text = str((final or {}).get("text") or "")
    # The world is everything the model could read: the prompt it started from - the question,
    # the prior refusal and the fragments already shown - plus the observations its own searches
    # bought. Reading only the observations called a fact "invisible" when it was sitting in the
    # prompt, and paid a refusal on an answerable question as if the corpus were empty.
    prompt_text = "\n".join(str(message.get("content") or "") for message in messages[:2])
    world = prompt_text + "\n" + "\n".join(str(turn.get("observation") or "") for turn in turns)
    visible = bool(reference) and fact_in(world, reference)
    refused = bool(final and final["kind"] == "refusal")
    # A searcher is not asked for an answer, so the answer reward measures nothing here: leaving
    # it out keeps `mean_reward` from appearing in a report that holds no answers.
    result = (
        None
        if mode == "search"
        else score(
            Turn(kind=(final or {}).get("kind") or "final", text=text, seen_ids=seen),
            reference=reference,
            category=str(meta.get("category") or ""),
            fact_visible=visible,
            # `meta.category` in these rows is always a refusal category, so the reward cannot
            # infer answerability from it: the row's own flags say it (`answerable_of`).
            answerable=answerable_of(meta),
            # Which fragment the answer cited, read from the same window `visible` came from:
            # without it the reward cannot tell a paraphrase from a neighbouring cell.
            cited_fact=cited_fragment_holds_fact(world, text, reference),
        )
    )
    cited = CITATION.findall(text)
    # A citation is valid only against the window this question actually produced: an id that
    # the model was never shown is a fabricated reference, and a fact next to it is not a find.
    valid_citations = bool(cited) and all(chunk in seen for chunk in cited)
    # Coverage is the searcher's whole job: the chunk that holds the fact has to be inside the
    # window it hands over. The loose reading (`reference` visible anywhere) is reported beside it
    # because a paraphrase in the window is not the same as the chunk the question was cut from.
    source = str(meta.get("source_chunk_id") or "").strip("[] ")
    return {
        "mode": mode,
        "coverage": bool(source) and source in seen,
        "coverage_text": visible,
        "handoff": handoff,
        # The id is what makes two runs comparable: `first_rows` already collapses the variants
        # of one question, and a stand that aligns models by question text alone cannot tell a
        # row that moved from a row that is missing.
        "id": str(meta.get("id") or ""),
        "query": query,
        "variant": str(meta.get("variant") or ""),
        # The row's flags, kept so a report can be recomputed later without the source set, and so
        # a reader can tell a fold's label (the window holds the answer) from the searcher set's
        # own (`search`/`stop`/`give-up`). The old report kept `fact_elsewhere` and nothing else,
        # and a reader who wanted to ask "was refusing here wrong?" had to guess from the label -
        # the same guess the metric made when it got it wrong.
        "answerable": answerable_of(meta),
        "fact_elsewhere": bool(meta.get("fact_elsewhere")),
        "fact_in_prompt": bool(meta.get("fact_in_prompt")),
        "fact_in_window": bool(meta.get("fact_in_window")),
        "unanswerable": bool(meta.get("unanswerable")),
        "answer": text,
        "reward": None if result is None else result.total,
        "terms": {} if result is None else result.terms,
        # A refusal that quotes the figure is not a found answer: one v2 row opened with
        # "в найденных фрагментах нет данных" and was still paid as a hit, because the number
        # it was refusing to confirm sat in the sentence.
        "found": bool(reference) and fact_in(text, reference) and valid_citations and not refused,
        "refused": refused,
        "citations_valid": valid_citations,
        "figures_outside": sorted(figures_outside(text, world, query)),
        "number_recall": number_recall(reference, text, query),
        "steps": steps,
        "tool_calls": calls,
        # What the searcher hands over. In `search` mode the product passes the window to the
        # plain answerer, and a stand that keeps only the score cannot rebuild that prompt - the
        # hybrid measurement would have to re-run the model to see what it had found.
        # Ordered, not sorted: the window is handed over in the order it was found, and plain
        # reads it top-down - a sorted list would render the fragments in an order no run had.
        "window_ids": list(seen),
        "window_text": "\n".join(
            str(turn.get("observation") or "") for turn in turns if turn.get("observation")
        ),
        "duplicates": duplicates,
        "malformed": malformed,
        # A run that stopped on the budget printed no answer at all, and a run that hit
        # `max_tokens` printed half of one. Both used to arrive in the report as "answered".
        # `budget` used to mean "no answer at all". With the forced final step it means "had to be
        # told to stop searching", which is a policy observation rather than a lost row.
        "budget": forced,
        "truncated": truncated,
        "seconds": round(seconds, 1),
    }


def summarise(rows: list[dict], mode: str = "answer") -> dict:
    answered = [row for row in rows if "error" not in row]
    with_fact = [row for row in answered if row["fact_elsewhere"]]
    # What the answerer was obliged to answer. Not `fact_elsewhere`: a `stop` row is answerable
    # with that flag `False`, and the window it was handed is where its answer is. Rows from an
    # older run carry no `answerable` field, so it is recomputed from the flags they did keep -
    # the same rule, not a second one.
    answerable = [row for row in answered if row.get("answerable", answerable_of(row))]
    control = [row for row in answered if not row.get("answerable", answerable_of(row))]
    empty = [row for row in answered if row.get("unanswerable")]
    recalls = [
        row["number_recall"]
        for row in answered
        if row.get("number_recall") is not None and mode != "search"
    ]
    seconds = sorted(row["seconds"] for row in answered)
    calls = [row["tool_calls"] for row in answered]

    def share(items: list[dict], predicate) -> float:
        return round(sum(1 for item in items if predicate(item)) / len(items), 3) if items else 0.0

    def verdict(items: list[dict], predicate) -> float | None:
        """A metric with no rows is `None`, not 0.0: a zero reads as a measurement."""
        return share(items, predicate) if items else None

    harness = {
        "questions": len(rows),
        "errors": len(rows) - len(answered),
        "mean_tool_calls": round(statistics.mean(calls), 2) if calls else 0,
        "calls_to_stop": round(statistics.mean(row["tool_calls"] for row in with_fact), 2)
        if with_fact
        else 0,
        "dup_rate": round(sum(row["duplicates"] for row in answered) / max(sum(calls), 1), 3),
        "malformed_calls": sum(row["malformed"] for row in answered),
        "seconds_p50": seconds[len(seconds) // 2] if seconds else None,
        "seconds_p95": seconds[min(len(seconds) - 1, int(len(seconds) * 0.95))]
        if seconds
        else None,
        "truncated": sum(1 for row in answered if row.get("truncated")),
        # `first_rows` keeps one row per question, and for 135 of 141 that row is the
        # `first-search` shape: the report has to say so, or "val" reads as "every shape".
        "variants": dict(collections.Counter(row.get("variant") or "?" for row in answered)),
    }
    if mode == "search":
        # No `found_rate` and no `over_decline`: those score an answer the searcher is not asked
        # for. What a searcher is paid for is a window, and the window is measured by coverage.
        return {
            **harness,
            "coverage": share(with_fact, lambda row: row["coverage"]),
            "coverage_text": share(with_fact, lambda row: row["coverage_text"]),
            "stop_share": share(with_fact, lambda row: row["handoff"] == "found"),
            "mean_tool_calls_covered": round(
                statistics.mean(row["tool_calls"] for row in with_fact if row["coverage"]), 2
            )
            if any(row["coverage"] for row in with_fact)
            else 0,
            "give_up_right": verdict(empty, lambda row: row["handoff"] == "not-found"),
            "false_stop": verdict(empty, lambda row: row["handoff"] == "found"),
            "empty_rows": len(empty),
            "handoffs": dict(collections.Counter(row["handoff"] or "?" for row in answered)),
        }
    return {
        **harness,
        "found_rate": share(answerable, lambda row: row["found"]),
        # `over_decline` is asked of the rows that have an answer: the plain sets say so with
        # `variant`, the searcher sets with their flags, and `answerable_of` reads both. It used to
        # be asked of `fact_elsewhere or variant == "positive"`, which left every `stop` row of a
        # fold out of the group its answers belonged to and inside `refusal_right`, where those
        # answers were counted as false.
        "over_decline": verdict(answerable, lambda row: row["refused"]),
        # `unanswerable` is the only flag that makes a refusal right on its own. The fallback is for
        # sets that predate it (deep-search-v1 marks all 320 rows `unanswerable=False`), and it asks
        # the same question of `variant` that the fold's label was meant to answer.
        "refusal_right": verdict(
            empty or [row for row in control if row.get("variant") == "refusal"],
            lambda row: row["refused"],
        ),
        "empty_rows": len(empty),
        "citation_rate": share(answered, lambda row: row["citations_valid"]),
        "figures_outside_rows": sum(1 for row in answered if row["figures_outside"]),
        "number_recall": round(statistics.mean(recalls), 3) if recalls else None,
        "mean_reward": round(
            statistics.mean(row["reward"] for row in answered if row["reward"] is not None), 3
        )
        if any(row["reward"] is not None for row in answered)
        else None,
        "answered": sum(1 for row in answered if not row["refused"]),
        "refused": sum(1 for row in answered if row["refused"]),
        "budget": sum(1 for row in answered if row.get("budget")),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", required=True)
    parser.add_argument("--model", default="LiquidAI/LFM3-1.7B")
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--endpoint", default=None, help="llama-server; overrides --model")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--max-new", type=int, default=512)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument(
        "--mode",
        choices=("answer", "search"),
        default="answer",
        help="search: строки искателя, завершение по finish_search, метрика - покрытие окна",
    )
    parser.add_argument("--max-steps", type=int, default=4)
    parser.add_argument("--max-tool-calls", type=int, default=6)
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", required=True)
    # An answerer set has several rows per question (one per variant); the searcher set must be
    # reduced to one, or a question is paid for twice.
    parser.add_argument("--all-rows", action="store_true")
    parser.add_argument(
        "--allow-thinking",
        action="store_true",
        help="run rows that leave the template's enable_thinking at its default (true)",
    )
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    from deep_env_client import Env

    source = pathlib.Path(args.rows).expanduser()
    rows = rows_all(source) if args.all_rows else first_rows(source)
    guard_rows(rows)
    guard_thinking(rows, allow=args.allow_thinking)
    if args.limit:
        rows = rows[: args.limit]
    out = pathlib.Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    done = completed_ids(out)
    policy = (
        ServerPolicy(args.endpoint, max_new=args.max_new, temperature=args.temperature)
        if args.endpoint
        else HfPolicy(args.model, args.adapter, max_new=args.max_new, temperature=args.temperature)
    )
    env = Env.from_file(args.url, args.token_file)
    print(json.dumps({"health": env.health()}, ensure_ascii=False), flush=True)

    results: list[dict] = []
    for index, row in enumerate(rows, 1):
        meta = row.get("meta") or {}
        query = question_of(row)
        if str(meta.get("id") or query) in done:
            continue
        result = run_one(
            policy,
            env,
            row,
            max_steps=args.max_steps,
            max_tool_calls=args.max_tool_calls,
            mode=args.mode,
        )
        results.append(result)
        with out.open("a") as handle:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        walked = (
            f"coverage={result.get('coverage')} handoff={result.get('handoff')}"
            if args.mode == "search"
            else f"found={result.get('found')} refused={result.get('refused')}"
        )
        print(
            f"{index}/{len(rows)} calls={result.get('tool_calls')} {walked} "
            f"{result.get('seconds')}s",
            flush=True,
        )

    # An empty sink is the normal first run, not an error: reading it before checking existence
    # killed the plain-v7 baseline with `FileNotFoundError` after the work was already done.
    lines = out.read_text().splitlines() if out.is_file() else []
    written = [json.loads(line) for line in lines if line.strip()]
    report = summarise(written, args.mode)
    report["mode"] = args.mode
    report["model"] = args.endpoint or args.model
    report["adapter"] = args.adapter
    print(json.dumps(report, ensure_ascii=False, indent=1), flush=True)
    # A partial run is not a result: the plain project once printed "19 of 108" and called it done.
    if len(written) < len(rows):
        print(f"НЕПОЛНЫЙ: {len(written)}/{len(rows)}", flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
