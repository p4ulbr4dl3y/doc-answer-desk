"""Does the real reward give a GRPO group anything to learn from?

`deep_grpo_smoke` proved that a step runs; its reward was a stand-in that paid for the shape of
the text, and a stand-in cannot tell us whether the policy has any signal. This one scores with
`labs/deep_reward.py` on final turns, so the numbers are the numbers the pilot will see.

Final turns are the honest first test because they need no environment: the prompt already
carries the tool results, and the only thing the model has to do is answer with the fact and a
citation that was really shown. A tool call from this prompt scores zero, which is also what the
served loop does at the step where it is expected to answer.

If every completion in a group earns the same score, the advantage is zero and the step teaches
nothing - that is what `frac_reward_zero_std` reports, and it is the one number that decides
whether GRPO is worth running on this prompt set at all.

    colabx -a <account> job start --name grpo-reward - < labs/deep_grpo_reward_smoke.py
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib

# The allocator holds whole segments; with a 15 GB card and a 128k vocabulary the difference
# between "fits" and "OOM" is often fragmentation, not size.
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

MODEL = "LiquidAI/LFM3-1.7B"
DATA = pathlib.Path("/content/deep-train.jsonl")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=2, help="prompts per step")
    parser.add_argument("--generations", type=int, default=8, help="completions per prompt")
    parser.add_argument("--steps", type=int, default=1)
    parser.add_argument("--max-new", type=int, default=192, help="tokens per completion")
    # A 6.5k prompt sampled eight times asks for 52k tokens of prefill in one batch, and that is
    # the whole card before the first completion is drawn. The eval of the policy is a separate,
    # slower run; this smoke exists to prove the reward and the step.
    parser.add_argument("--max-prompt-tokens", type=int, default=3600)
    parser.add_argument("--data", default=str(DATA))
    parser.add_argument("--out", default="/content/runs/grpo-reward")
    return parser.parse_args()


def final_rows(path: pathlib.Path, count: int) -> list[dict]:
    """Short final turns, mixed by category.

    The forward pass materialises logits over every prompt token at once and the vocabulary is
    128k wide, so a 14k-token prompt asks the card for 30 GiB in a single tensor. Short rows keep
    this a test of the reward, not of the allocator. Taking them in file order is not neutral:
    the shards are written per variant, so the first rows are all one shape of a question. Sort
    by length, then take every other one to keep the mix.
    """
    answers, refusals = [], []
    for line in pathlib.Path(path).read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        meta = row.get("meta") or {}
        if meta.get("turn") != "final" or not meta.get("reference"):
            continue
        # Two kinds of row, two things to learn: a turn that answers with the fact, and a turn
        # that says the corpus has nothing. A batch of one kind measures half the reward.
        bucket = answers if meta.get("fact_in_answer") else refusals
        bucket.append(row)
    for bucket in (answers, refusals):
        bucket.sort(key=lambda row: sum(len(str(m.get("content") or "")) for m in row["prompt"]))
    picked: list[dict] = []
    while len(picked) < count and (answers or refusals):
        for bucket in (answers, refusals):
            if bucket and len(picked) < count:
                picked.append(bucket.pop(0))
    return picked


def turn_of(text: str) -> str:
    """Which shape of answer the completion is, decided the way the served loop decides it.

    The loop reads a tool call out of the text before it reads anything else, so a completion
    that opens a tool call is a search even if it also contains prose.
    """
    from deep_reward import is_refusal

    body = text or ""
    if "</tool_call>" in body or "<tool_call>" in body:
        return "tool_call"
    return "refusal" if is_refusal(body) else "final"


def main() -> None:
    args = parse_args()
    import torch
    from datasets import Dataset
    from deep_fact import fact_in
    from deep_reward import CITATION, Turn, score
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import GRPOConfig, GRPOTrainer

    candidates = final_rows(pathlib.Path(args.data), args.rows * 6)
    tools = candidates[0].get("tools")
    kwargs = candidates[0].get("chat_template_kwargs", {})

    tokenizer = AutoTokenizer.from_pretrained(MODEL, trust_remote_code=True, padding_side="left")
    model = AutoModelForCausalLM.from_pretrained(
        MODEL, dtype=torch.float16, device_map={"": 0}, trust_remote_code=True
    )

    rows, texts, references, categories, visible, seen = [], [], [], [], [], []
    for row in candidates:
        text = tokenizer.apply_chat_template(
            row["prompt"],
            tools=row.get("tools") or tools,
            add_generation_prompt=True,
            tokenize=False,
            **kwargs,
        )
        if len(tokenizer(text, add_special_tokens=False)["input_ids"]) > args.max_prompt_tokens:
            continue
        if len(texts) >= args.rows:
            break
        meta = row.get("meta") or {}
        rows.append(row)
        texts.append(text)
        references.append(str(meta["reference"]))
        categories.append(str(meta.get("category") or ""))
        # What the model has already been shown in this conversation: the fact may or may not be
        # among it, and that single bit decides whether a refusal is honest or a failure.
        visible.append(bool(fact_in(text, str(meta["reference"]))))
        seen.append(sorted(CITATION.findall(text)))
    print(
        f"SMOKE prompts={len(texts)} tokens={[len(tokenizer(t)['input_ids']) for t in texts]} "
        f"fact_visible={visible}",
        flush=True,
    )

    collected: list[dict] = []

    def reward(completions: list[str], **columns: object) -> list[float]:
        """The production reward, with the row's own reference and window."""
        scores = []
        for index, completion in enumerate(completions):
            body = completion if isinstance(completion, str) else str(completion)
            turn = Turn(
                kind=turn_of(body),
                text=body,
                observation="",
                seen_ids=frozenset(seen[index % len(seen)]),
            )
            result = score(
                turn,
                reference=references[index % len(references)],
                category=categories[index % len(categories)],
                fact_visible=visible[index % len(visible)],
            )
            scores.append(result.total)
            collected.append(
                {
                    "kind": turn.kind,
                    "total": result.total,
                    "terms": result.terms,
                    "text": body[:120],
                }
            )
        return scores

    dataset = Dataset.from_dict({"prompt": texts})
    config = GRPOConfig(
        output_dir=args.out,
        max_steps=args.steps,
        per_device_train_batch_size=args.rows * args.generations,
        gradient_accumulation_steps=1,
        num_generations=args.generations,
        max_completion_length=args.max_new,
        temperature=1.0,
        beta=0.0,
        loss_type="dr_grpo",
        learning_rate=1e-6,
        logging_steps=1,
        save_strategy="no",
        report_to=[],
        bf16=False,
        fp16=True,
        gradient_checkpointing=True,
    )
    trainer = GRPOTrainer(
        model=model,
        reward_funcs=[reward],
        args=config,
        train_dataset=dataset,
        processing_class=tokenizer,
        peft_config=LoraConfig(
            r=16,
            lora_alpha=32,
            lora_dropout=0.05,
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
            task_type="CAUSAL_LM",
        ),
    )
    stats = trainer.train()
    rewards = [item["total"] for item in collected]
    by_kind: dict[str, int] = {}
    for item in collected:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
    print(
        json.dumps(
            {
                "loss": stats.training_loss,
                "steps": stats.global_step,
                "rewards": rewards,
                "distinct": sorted(set(rewards)),
                "kinds": by_kind,
                "peak_gpu_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
                "samples": collected[:4],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
