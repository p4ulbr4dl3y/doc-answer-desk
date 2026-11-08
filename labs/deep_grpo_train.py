"""GRPO on deep turns: the reward is the served reward, the tool is the served tool.

The smoke (`deep_grpo_reward_smoke.py`) proved that TRL takes this dataset and that the reward
gives a group a spread on a final turn. This is the run itself, on all turns, with the tool
executed in the reward for the completions that call it.

One row is one assistant decision: the prompt is everything the model had at that moment, the
completion is the decision. A completion that calls `search_documents` is executed against the
served environment and scored on whether the window it got back holds the fact; a completion
that answers is scored on the fact and on the citations it was really shown. That is why the
tool runs in the reward and not through `rollout_func` - the three defects of that path on TRL
1.17.1 are in `docs/plans/grpo-deep-policy.md`.

Two numbers decide whether a step is worth anything, and both are printed by TRL:
`frac_reward_zero_std` (a group where everyone scored the same teaches nothing) and
`completions/clipped_ratio` (a policy that never stops is not a policy). The per-kind report
below exists because a run can look healthy while every completion is a refusal.

    colabx -a <account> job start --name grpo-deep - < labs/deep_grpo_train.py
    # environment on firebat, frozen reranker fleet, see docs/plans/deep-training-and-eval.md
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import pathlib

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

MODEL = "LiquidAI/LFM3-1.7B"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/content/deep-data/train.jsonl")
    parser.add_argument("--out", default="/content/runs/grpo-deep")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--adapter", default="", help="the SFT adapter to start from")
    parser.add_argument("--rows", type=int, default=2, help="prompts per step")
    parser.add_argument("--generations", type=int, default=4)
    parser.add_argument("--steps", type=int, default=-1)
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--lr", type=float, default=1e-6)
    parser.add_argument("--beta", type=float, default=0.04)
    parser.add_argument("--max-new", type=int, default=256)
    parser.add_argument("--max-prompt-tokens", type=int, default=4096)
    parser.add_argument("--prompts", type=int, default=0, help="0 = every row that fits")
    parser.add_argument("--url", default="http://127.0.0.1:9101")
    parser.add_argument("--token-file", default="/content/env.token")
    parser.add_argument("--save-steps", type=int, default=25)
    return parser.parse_args()


def chunks(value: str) -> frozenset[str]:
    """The ids a prompt already showed, carried as one comma-joined column.

    A nested list would be a nicer column and an awkward one to repeat across generations; a
    string is what TRL can copy, and the split is decided in one place.
    """
    return frozenset(part for part in str(value).split(",") if part)


def load_rows(path: pathlib.Path, tokenizer, limit: int, max_tokens: int) -> list[dict]:
    """Rows that fit the card, mixed between decisions.

    Tool calls and final answers are sampled in turn: a set of only finals teaches the model to
    answer without looking, a set of only calls teaches it to look forever, and the served loop
    needs both from the same policy.
    """
    calls, finals = [], []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        meta = row.get("meta") or {}
        if not meta.get("reference"):
            continue
        bucket = finals if meta.get("turn") == "final" else calls
        bucket.append(row)
    for bucket in (calls, finals):
        bucket.sort(key=lambda row: sum(len(str(m.get("content") or "")) for m in row["prompt"]))

    picked: list[dict] = []
    while (calls or finals) and (not limit or len(picked) < limit):
        for bucket in (calls, finals):
            while bucket and (not limit or len(picked) < limit):
                row = bucket.pop(0)
                text = tokenizer.apply_chat_template(
                    row["prompt"],
                    tools=row.get("tools"),
                    add_generation_prompt=True,
                    tokenize=False,
                    **(row.get("chat_template_kwargs") or {}),
                )
                if len(tokenizer(text, add_special_tokens=False)["input_ids"]) > max_tokens:
                    continue
                row["_text"] = text
                picked.append(row)
                break
    return picked


def tool_turn(body: str, observation: str, shown: frozenset[str]):
    """The turn a search decision is scored as.

    `seen_ids` is what the prompt already showed, *before* the call. Passing what the model has
    after it - prompt plus observation - makes every observation a subset of itself, so every
    search reads as a repeat: `search_repeated` fires on all of them, `search_found` never does,
    and a group of completions that all search scores -0.2 with zero spread. That is a silent
    failure - the run trains, the loss moves, and nothing is learned - so the constructor is
    pinned by a test.
    """
    from deep_reward import Turn

    return Turn(kind="tool_call", text=body, observation=observation, seen_ids=shown)


def main() -> None:
    args = parse_args()
    import sys

    import torch
    from datasets import Dataset
    from deep_env_client import Env
    from deep_fact import cited_fragment_holds_fact, fact_in
    from deep_reward import CITATION, Turn, is_refusal, score
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import GRPOConfig, GRPOTrainer

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from deep_rollout_eval import parse_call, queries_of

    tokenizer = AutoTokenizer.from_pretrained(
        args.model, trust_remote_code=True, padding_side="left"
    )
    rows = load_rows(pathlib.Path(args.data), tokenizer, args.prompts, args.max_prompt_tokens)
    if not rows:
        raise SystemExit("нет строк, которые влезают в --max-prompt-tokens")
    env = Env.from_file(args.url, args.token_file)
    print(json.dumps({"rows": len(rows), "health": env.health()}, ensure_ascii=False), flush=True)

    model = AutoModelForCausalLM.from_pretrained(
        args.model, dtype=torch.float16, device_map={"": 0}, trust_remote_code=True
    )
    if args.adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, args.adapter).merge_and_unload()

    by_kind = collections.Counter()
    scored: list[dict] = []
    # One number per group: if every generation in a group earned the same reward, the
    # advantage is zero and the step trains nothing. A flat `mean_reward` cannot show that.
    spreads: list[float] = []

    def reward(
        completions: list[str],
        reference: list[str],
        category: list[str],
        answerable: list[bool],
        visible: list[bool],
        seen: list[str],
        anchor: list[str],
        world: list[str],
        **_: object,
    ) -> list[float]:
        """One score per completion, against the row's own reference and the served tool.

        Everything the reward needs arrives as a dataset column, repeated once per generation by
        TRL. Reading rows by position instead would be correct only while the order holds - one
        shuffle and every completion is scored against another question's reference, silently.
        """
        scores = []
        for index, completion in enumerate(completions):
            body = completion if isinstance(completion, str) else str(completion)

            if "<tool_call>" in body:
                # The tool runs here, not in a rollout loop: the completion is the decision, the
                # observation is its consequence, and the reward reads the window it produced.
                call = parse_call(body)
                queries = queries_of(call) if call else []
                if not queries:
                    scores.append(-0.5)
                    by_kind["bad_call"] += 1
                    continue
                shown = chunks(seen[index])
                observed = env.call(queries, seen_ids=sorted(shown), anchor=anchor[index])
                turn = tool_turn(body, observed.text, shown)
                by_kind["tool_call"] += 1
            else:
                turn = Turn(
                    kind="refusal" if is_refusal(body) else "final",
                    text=body,
                    seen_ids=chunks(seen[index]),
                )
                by_kind[turn.kind] += 1

            result = score(
                turn,
                reference=reference[index],
                category=category[index],
                fact_visible=bool(visible[index]),
                # Without this column every refusal on a question whose fact still had searches
                # left in the budget was paid the full refusal reward - the reward would have
                # taught the policy to close the loop early, which is the failure being fixed.
                answerable=bool(answerable[index]),
                # Only the prompt: a completion's own observation is not in this window, and a
                # "cannot tell" must stay unpunished rather than guess.
                cited_fact=cited_fragment_holds_fact(world[index], body, reference[index]),
            )
            scores.append(result.total)
            scored.append({"kind": turn.kind, "total": result.total, "terms": result.terms})
        if scores:
            spreads.append(max(scores) - min(scores))
        return scores

    dataset = Dataset.from_dict(
        {
            "prompt": [row["_text"] for row in rows],
            "reference": [str(row["meta"]["reference"]) for row in rows],
            "category": [str(row["meta"].get("category") or "") for row in rows],
            "answerable": [bool(row["meta"].get("fact_elsewhere")) for row in rows],
            "visible": [fact_in(row["_text"], str(row["meta"]["reference"])) for row in rows],
            "seen": [",".join(CITATION.findall(row["_text"])) for row in rows],
            "anchor": [str(row["meta"].get("query") or "") for row in rows],
            # The window as the model received it: the reward needs it to see which fragment an
            # answer cited, because `visible` alone cannot tell a paraphrase from a neighbour.
            "world": [row["_text"] for row in rows],
        }
    )
    trainer = GRPOTrainer(
        model=model,
        reward_funcs=reward,
        args=GRPOConfig(
            output_dir=args.out,
            max_steps=args.steps,
            num_train_epochs=args.epochs,
            per_device_train_batch_size=args.rows * args.generations,
            generation_batch_size=args.rows * args.generations,
            num_generations=args.generations,
            max_completion_length=args.max_new,
            learning_rate=args.lr,
            beta=args.beta,
            loss_type="dr_grpo",
            logging_steps=1,
            save_steps=args.save_steps,
            save_strategy="steps",
            report_to=[],
            bf16=False,
            fp16=True,
            # The pool's rows carry tool results, so sequences reach 3.5-4k tokens and four
            # generations of them exhaust a T4 at step 0 without this.
            gradient_checkpointing=True,
        ),
        train_dataset=dataset,
        processing_class=tokenizer,
        peft_config=LoraConfig(
            r=16,
            lora_alpha=32,
            lora_dropout=0.0,
            bias="none",
            task_type="CAUSAL_LM",
            # The same nine modules the SFT adapter uses: LFM3 names its MLP w1/w2/w3 and
            # keeps its convolutions in in_proj/out_proj, so Llama's up_proj/down_proj match
            # nothing and PEFT does not complain - the pilot trains fewer modules than the
            # model it continues from, which is a different experiment, not a smaller one.
            target_modules=[
                "q_proj",
                "k_proj",
                "v_proj",
                "o_proj",
                "in_proj",
                "out_proj",
                "w1",
                "w2",
                "w3",
            ],
        ),
    )
    trainer.train()

    kinds = dict(by_kind)
    # Which term paid, and how often: a flat reward is indistinguishable from a good one in the
    # mean alone, and `search_found` never firing is exactly the thing a pilot has to show.
    terms: dict[str, dict[str, float]] = {}
    for row in scored:
        for name, value in row["terms"].items():
            slot = terms.setdefault(name, {"sum": 0.0, "fired": 0})
            slot["sum"] = round(slot["sum"] + float(value), 3)
            slot["fired"] += int(bool(value))
    print(
        json.dumps(
            {
                "kinds": kinds,
                "mean_reward": round(sum(s["total"] for s in scored) / max(len(scored), 1), 3),
                "groups": len(spreads),
                "frac_reward_zero_std": round(
                    sum(1 for spread in spreads if spread == 0) / max(len(spreads), 1), 3
                ),
                "terms": terms,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    if scored and not set(kinds) & {"tool_call", "final"}:
        raise SystemExit("ни одного завершённого хода: смотрите clipped_ratio и chat template")


if __name__ == "__main__":
    main()
