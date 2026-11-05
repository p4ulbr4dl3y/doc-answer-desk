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
  * `fact_elsewhere=False` - the corpus has nothing: the agent must refuse instead of composing
    an answer out of neighbouring numbers.

One row per question, appended to `--out` and skipped on re-run, and the run fails if fewer
questions were answered than asked - a partial run once printed "19 of 108" as a result.

    python labs/deep_rollout_eval.py --rows ~/.cache/ocrrag/sft/dataset/deep-v1/val.jsonl \
        --model LiquidAI/LFM3-1.7B --adapter out/sft --url http://127.0.0.1:9101 \
        --token-file ~/.cache/ocrrag/deep-trace/env.token --out /tmp/eval/sft.jsonl
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import statistics
import sys
import time
import urllib.request
import uuid

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_fact import fact_in  # noqa: E402
from deep_reward import CITATION, Turn, is_refusal, score  # noqa: E402
from facts import figures_outside, number_recall  # noqa: E402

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


def queries_of(call: dict) -> list[str]:
    """The schema takes a list; the model writes one query per line."""
    raw = call["arguments"].get("queries") or ""
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    return [line.strip() for line in str(raw).split("\n") if line.strip()]


class HfPolicy:
    """A model in this process: the adapter is compared before it is merged and quantised."""

    def __init__(
        self, model: str, adapter: str | None, *, max_new: int, temperature: float
    ) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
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
                    "function": {"name": call["name"], "arguments": {"queries": queries_of(call)}},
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
        with urllib.request.urlopen(request, timeout=900) as response:
            payload = json.loads(response.read())
        message = payload["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return {"role": "assistant", "content": message.get("content") or ""}
        return {
            "role": "assistant",
            "content": None,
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


def first_rows(path: pathlib.Path) -> list[dict]:
    """One row per question, the shortest one - that is the question before any search."""
    by_query: dict[str, dict] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        query = str((row.get("meta") or {}).get("query") or "")
        if not query or not (row.get("meta") or {}).get("reference"):
            continue
        length = sum(len(str(message.get("content") or "")) for message in row["prompt"])
        if query not in by_query or length < by_query[query][0]:
            by_query[query] = (length, row)
    return [row for _, row in sorted(by_query.values(), key=lambda item: item[0])]


def run_one(policy, env, row: dict, *, max_steps: int, max_tool_calls: int) -> dict:
    meta = row.get("meta") or {}
    query = str(meta.get("query") or "")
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
    steps = 0
    turns: list[dict] = []
    while steps < max_steps:
        steps += 1
        try:
            reply = policy.reply(messages, tools, kwargs)
        except Exception as error:  # a dead server must be reported, not hidden
            return {"query": query, "error": f"{type(error).__name__}: {error}", "turns": turns}
        calls_in_reply = reply.get("tool_calls") or []
        if not calls_in_reply:
            text = reply.get("content") or ""
            messages.append(reply)
            turns.append({"kind": "final" if not is_refusal(text) else "refusal", "text": text})
            break
        if calls >= max_tool_calls:
            turns.append({"kind": "budget", "text": ""})
            break
        messages.append(reply)
        for call in calls_in_reply:
            arguments = call["function"]["arguments"]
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
        if calls >= max_tool_calls:
            break
    seconds = time.monotonic() - started

    final = next((turn for turn in reversed(turns) if turn["kind"] in ("final", "refusal")), None)
    text = str((final or {}).get("text") or "")
    window = "\n".join(str(turn.get("observation") or "") for turn in turns)
    visible = bool(reference) and fact_in(window, reference)
    result = score(
        Turn(kind=(final or {}).get("kind") or "final", text=text, seen_ids=seen),
        reference=reference,
        category=str(meta.get("category") or ""),
        fact_visible=visible,
    )
    cited = CITATION.findall(text)
    # A citation is valid only against the window this question actually produced: an id that
    # the model was never shown is a fabricated reference, and a fact next to it is not a find.
    valid_citations = bool(cited) and all(chunk in seen for chunk in cited)
    return {
        "query": query,
        "variant": str(meta.get("variant") or ""),
        "fact_elsewhere": bool(meta.get("fact_elsewhere")),
        "answer": text,
        "reward": result.total,
        "terms": result.terms,
        "found": bool(reference) and fact_in(text, reference) and valid_citations,
        "refused": bool(final and final["kind"] == "refusal"),
        "citations_valid": valid_citations,
        "figures_outside": sorted(figures_outside(text, window)),
        "number_recall": number_recall(reference, text, query),
        "steps": steps,
        "tool_calls": calls,
        "duplicates": duplicates,
        "malformed": malformed,
        "seconds": round(seconds, 1),
    }


def summarise(rows: list[dict]) -> dict:
    answered = [row for row in rows if "error" not in row]
    with_fact = [row for row in answered if row["fact_elsewhere"]]
    without = [row for row in answered if not row["fact_elsewhere"]]
    recalls = [row["number_recall"] for row in answered if row["number_recall"] is not None]
    seconds = sorted(row["seconds"] for row in answered)
    calls = [row["tool_calls"] for row in answered]

    def share(items: list[dict], predicate) -> float:
        return round(sum(1 for item in items if predicate(item)) / len(items), 3) if items else 0.0

    return {
        "questions": len(rows),
        "errors": len(rows) - len(answered),
        "found_rate": share(with_fact, lambda row: row["found"]),
        "over_decline": share(with_fact, lambda row: row["refused"]),
        "refusal_right": share(without, lambda row: row["refused"]),
        "citation_rate": share(answered, lambda row: row["citations_valid"]),
        "figures_outside_rows": sum(1 for row in answered if row["figures_outside"]),
        "number_recall": round(statistics.mean(recalls), 3) if recalls else None,
        "mean_reward": round(statistics.mean(row["reward"] for row in answered), 3)
        if answered
        else 0,
        "mean_tool_calls": round(statistics.mean(calls), 2) if calls else 0,
        "dup_rate": round(sum(row["duplicates"] for row in answered) / max(sum(calls), 1), 3),
        "malformed_calls": sum(row["malformed"] for row in answered),
        "seconds_p50": seconds[len(seconds) // 2] if seconds else None,
        "seconds_p95": seconds[min(len(seconds) - 1, int(len(seconds) * 0.95))]
        if seconds
        else None,
        "answered": sum(1 for row in answered if not row["refused"]),
        "refused": sum(1 for row in answered if row["refused"]),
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
    parser.add_argument("--max-steps", type=int, default=4)
    parser.add_argument("--max-tool-calls", type=int, default=6)
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    from deep_env_client import Env

    rows = first_rows(pathlib.Path(args.rows).expanduser())
    if args.limit:
        rows = rows[: args.limit]
    out = pathlib.Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        done = {json.loads(line)["query"] for line in out.read_text().splitlines() if line.strip()}
    policy = (
        ServerPolicy(args.endpoint, max_new=args.max_new, temperature=args.temperature)
        if args.endpoint
        else HfPolicy(args.model, args.adapter, max_new=args.max_new, temperature=args.temperature)
    )
    env = Env.from_file(args.url, args.token_file)
    print(json.dumps({"health": env.health()}, ensure_ascii=False), flush=True)

    results: list[dict] = []
    for index, row in enumerate(rows, 1):
        query = str((row.get("meta") or {}).get("query") or "")
        if query in done:
            continue
        result = run_one(
            policy, env, row, max_steps=args.max_steps, max_tool_calls=args.max_tool_calls
        )
        results.append(result)
        with out.open("a") as handle:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        print(
            f"{index}/{len(rows)} calls={result.get('tool_calls')} found={result.get('found')} "
            f"refused={result.get('refused')} {result.get('seconds')}s",
            flush=True,
        )

    written = [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
    report = summarise(written)
    report["model"] = args.endpoint or args.model
    report["adapter"] = args.adapter
    print(json.dumps(report, ensure_ascii=False, indent=1), flush=True)
    # A partial run is not a result: the plain project once printed "19 of 108" and called it done.
    if len(written) < len(rows):
        print(f"НЕПОЛНЫЙ: {len(written)}/{len(rows)}", flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
