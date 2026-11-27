"""Does the group have signal? Sample the policy on deep prompts and score each turn.

This is the measurement that decides whether SFT is a prerequisite for GRPO. The base model
calls tools well (BFCL V4 71.39 on the card), so the question is not whether it can emit a
`<tool_call>` - it is whether *our* prompt - a refused question, a window of fragments, a
citation convention - gets a spread of rewards or eight identical zeroes. A group where every
sample scores the same teaches nothing, and no learning rate fixes that.

Two modes:

  format - no retrieval. Grades what the model wrote: is the call parseable, are the arguments
           the schema's, does a final answer cite an id that was in its window. Cheap enough
           to run on 100 prompts before any collection finishes.
  full   - executes each search through the served environment, so the reward is the real one.
           Needs the env server and costs one rerank per sampled call.

    python labs/deep_eval.py --model LiquidAI/LFM3-1.7B --rows ~/.cache/.../val.jsonl --limit 20
    python labs/deep_eval.py --model ... --adapter out/sft --url http://127.0.0.1:9101 \
        --token-file ~/.cache/ocrrag/deep-trace/env.token --mode full
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import statistics
import sys
from collections import Counter

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_fact import fact_in  # noqa: E402
from deep_reward import CITATION, Turn, is_refusal, score  # noqa: E402

TOOL_CALL = re.compile(r"<tool_call>(.*?)</tool_call>", re.S)
FUNCTION = re.compile(r"<function=([^>\s]+)>")
PARAMETER = re.compile(r"<parameter=([^>\s]+)>(.*?)(?=</parameter>|</function>|$)", re.S)


def shape_of(text: str) -> str:
    """What the model wrote, in the three shapes a deep turn can take."""
    if parse_call(text):
        return "tool_call"
    return "refusal" if is_refusal(text) else "final"


def target_shape(row: dict) -> str:
    completion = (row.get("completion") or [{}])[0]
    if completion.get("tool_calls"):
        return "tool_call"
    return shape_of(str(completion.get("content") or ""))


def parse_call(text: str) -> dict | None:
    """LFM3's XML, read the way the served stack reads it. `None` means unparseable."""
    block = TOOL_CALL.search(text)
    if not block:
        return None
    body = block.group(1)
    name = FUNCTION.search(body)
    if not name:
        return None
    arguments = {key.strip(): value.strip() for key, value in PARAMETER.findall(body)}
    return {"name": name.group(1).strip(), "arguments": arguments}


def window_ids(row: dict) -> frozenset[str]:
    """The chunks the prompt shows: a citation to any of them is verifiable by the reader."""
    text = "\n".join(str(message.get("content") or "") for message in row["prompt"])
    return frozenset(CITATION.findall(text))


def grade(
    text: str, row: dict, *, observation: str = "", seen: frozenset[str] = frozenset()
) -> dict:
    reference = str(row["meta"].get("reference") or "")
    category = str(row["meta"].get("category") or "")
    call = parse_call(text)
    if call is not None:
        turn = Turn(kind="tool_call", text=text, observation=observation, seen_ids=seen)
        schema_ok = call["name"] == "search_documents" and "queries" in call["arguments"]
        result = score(turn, reference=reference, category=category, fact_visible=False)
        return {
            "kind": "tool_call",
            "total": result.total,
            "schema_ok": schema_ok,
            "terms": result.terms,
        }
    kind = "refusal" if is_refusal(text) else "final"
    result = score(
        Turn(kind=kind, text=text, seen_ids=seen or window_ids(row)),
        reference=reference,
        category=category,
        fact_visible=False,
    )
    cited = CITATION.findall(text)
    return {
        "kind": kind,
        "total": result.total,
        "schema_ok": None,
        "cited_in_window": bool(cited)
        and all(chunk in (seen or window_ids(row)) for chunk in cited),
        "has_fact": bool(reference) and fact_in(text, reference),
        "terms": result.terms,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="LiquidAI/LFM3-1.7B")
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--rows", required=True)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--generations", type=int, default=8)
    parser.add_argument("--max-new", type=int, default=256)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--mode", choices=("format", "full"), default="format")
    parser.add_argument(
        "--device",
        default="auto",
        help="auto picks cuda, then mps, then cpu - the format pass needs no environment",
    )
    parser.add_argument(
        "--mix",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="interleave answer- and refusal-target prompts instead of taking the shortest N",
    )
    parser.add_argument(
        "--max-prompt-tokens",
        type=int,
        default=0,
        help="skip longer rows instead of paying the math fallback for them; 0 = no bound",
    )
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(
        args.model, trust_remote_code=True, padding_side="left"
    )
    # `device_map={"": 0}` meant cuda:0 and nothing else, which is why this pass only ever ran on
    # the card. The format mode touches no environment, so a Mac can answer the same question
    # (does the policy have signal?) while the card trains.
    if args.device == "auto":
        device = (
            "cuda:0"
            if torch.cuda.is_available()
            else "mps"
            if torch.backends.mps.is_available()
            else "cpu"
        )
    else:
        device = args.device
    dtype = torch.float16 if device != "cpu" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(
        args.model, dtype=dtype, device_map={"": device}, trust_remote_code=True
    )
    model.eval()
    if args.adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, args.adapter)

    env = None
    if args.mode == "full":
        from deep_env_client import Env

        env = Env.from_file(args.url, args.token_file)

    rows = [
        json.loads(line)
        for line in pathlib.Path(args.rows).expanduser().read_text().splitlines()
        if line.strip()
    ]
    # One row per question: a question sampled at three turns would weight its own failure thrice.
    # The shortest row of a question is the policy's first move - no search behind it yet - and its
    # prompt is 1-3k tokens instead of the 16k a fourth tool turn carries. That bound is not
    # cosmetic: LFM3 is GQA, `enable_gqa=True` has no memory-efficient kernel, and the math
    # fallback allocates fp32 (16 heads, S, S) - 16 GiB at S=16k, measured on the Mac as a
    # 17 GiB process. `--max-prompt-tokens` keeps the fallback harmless.
    by_query: dict[str, tuple[int, dict]] = {}
    for row in rows:
        length = sum(len(str(message.get("content") or "")) for message in row["prompt"])
        query = str(row["meta"].get("query") or "")
        if query not in by_query or length < by_query[query][0]:
            by_query[query] = (length, row)
    ordered = [row for _, row in sorted(by_query.values(), key=lambda item: item[0])]
    if args.mix:
        # The shortest-first order is almost all refusal-target prompts (a refusal trace is
        # short), and a group where every sample refuses scores the same every time: the
        # zero-std gate then reads "no signal" while the set is simply easy. Two answer-target
        # prompts per refusal-target prompt keeps both halves in the measurement.
        answered = [r for r in ordered if (r.get("meta") or {}).get("outcome") == "answer"]
        refused = [r for r in ordered if (r.get("meta") or {}).get("outcome") == "refusal"]
        mixed: list[dict] = []
        index = 0
        while len(mixed) < len(ordered):
            for _ in range(2):
                if index < len(answered):
                    mixed.append(answered[index])
            if index < len(refused):
                mixed.append(refused[index])
            index += 1
        ordered = mixed
    sample = ordered[: args.limit]

    groups: list[list[float]] = []
    kinds: Counter[str] = Counter()
    schema_ok = schema_total = cited_ok = call_attempts = 0
    shapes: Counter[str] = Counter()
    shape_hit: Counter[str] = Counter()
    examples: list[dict] = []
    skipped = 0
    for row in sample:
        tools = row.get("tools")
        kwargs = row.get("chat_template_kwargs") or {}
        text = tokenizer.apply_chat_template(
            row["prompt"], tools=tools, add_generation_prompt=True, tokenize=False, **kwargs
        )
        encoded = tokenizer(text, add_special_tokens=False, return_tensors="pt")
        if args.max_prompt_tokens and encoded["input_ids"].shape[1] > args.max_prompt_tokens:
            skipped += 1
            continue
        ids = encoded.to(model.device)
        with torch.no_grad():
            out = model.generate(
                **ids,
                max_new_tokens=args.max_new,
                do_sample=True,
                temperature=args.temperature,
                top_p=1.0,
                top_k=0,
                # The group is the whole measurement: `frac_reward_zero_std` is computed over the
                # samples of one prompt, and with one sample per prompt it reads 1.0 by
                # construction - the report said "no GRPO signal" without ever sampling a second
                # completion of the same question.
                num_return_sequences=args.generations,
                pad_token_id=tokenizer.eos_token_id,
            )
        completions = [
            tokenizer.decode(sequence[ids["input_ids"].shape[1] :], skip_special_tokens=True)
            for sequence in out
        ]
        seen = window_ids(row)
        graded = []
        for completion in completions:
            observation = ""
            if env is not None and parse_call(completion):
                call = parse_call(completion)
                queries = str(call["arguments"].get("queries") or "").split("\n")
                queries = [query.strip() for query in queries if query.strip()]
                got = env.call(
                    queries, seen_ids=sorted(seen), anchor=str(row["meta"].get("query") or "")
                )
                observation = got.text
                seen = seen | frozenset(got.ids)
            result = grade(completion, row, observation=observation, seen=seen)
            # Shape agreement is the format measurement: a refusal on a turn whose teacher
            # called a tool is not "a refusal that was rewarded" - it is a miss, and the reward
            # cannot say so because the served rule has no idea what the turn was for. The
            # first p130 run read 0.868 mean reward while 32 of 36 samples refused, including
            # turns whose target was a search.
            want = target_shape(row)
            got = shape_of(completion)
            shapes[want] += 1
            shape_hit[want] += int(got == want)
            kinds[result["kind"]] += 1
            if "<tool_call" in completion:
                call_attempts += 1
                schema_total += 1
                schema_ok += int(bool(parse_call(completion)) and bool(result.get("schema_ok")))
            if result.get("cited_in_window"):
                cited_ok += 1
            graded.append(result["total"])
            if len(examples) < 4:
                examples.append(
                    {"kind": result["kind"], "total": result["total"], "text": completion[:220]}
                )
        groups.append(graded)

    per_prompt = [sum(group) / len(group) for group in groups]
    # The number the plan asks for: a group whose rewards are all equal gives zero gradient, and
    # `frac_reward_zero_std` is how often that happens across the sampled prompts. With G=8 the
    # scale is coarse, so the check is on distinct values, not on a computed standard deviation.
    zero_std = sum(1 for group in groups if len(set(group)) == 1) / len(groups) if groups else 0.0
    report = {
        "model": args.model,
        "adapter": args.adapter,
        "mode": args.mode,
        "prompts": len(sample) - skipped,
        "skipped_too_long": skipped,
        "generations": args.generations,
        "mean_reward": round(statistics.mean(per_prompt), 3) if per_prompt else 0,
        "kinds": dict(kinds),
        "frac_reward_zero_std": round(zero_std, 3),
        "format_hit_rate": round(sum(shape_hit.values()) / max(sum(shapes.values()), 1), 3),
        "format_by_target": {
            target: [shape_hit[target], count] for target, count in sorted(shapes.items())
        },
        "call_attempts": call_attempts,
        "tool_parse_rate": round(schema_ok / max(call_attempts, 1), 3),
        "cited_in_window_rate": round(cited_ok / max(sum(kinds.values()), 1), 3),
        "reward_std_mean": round(
            statistics.mean(statistics.pstdev(group) for group in groups) if groups else 0.0, 3
        ),
        "examples": examples,
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
