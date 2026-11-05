"""Can TRL 1.17.1 run one step of our deep policy at all? Three paths, one that works.

The path we wanted was `rollout_func` + `tools=`: it lets us execute the search ourselves and
keeps the completion purely sampled. On this TRL version it is not usable - three shape
disagreements in a row, each one a dead end on its own:

  1. `_generate` builds `per_prompt_tools` of `len(prompts)` and indexes it by the completion
     index (`len(prompts) * num_generations`) - IndexError (`grpo_trainer.py:2334`);
  2. `_calculate_rewards` sizes its tensor by `len(prompts)` while `completions` holds one entry
     per completion - "returned 4 rewards, but 2 were expected";
  3. `advantages` then comes back with one entry per prompt while `prompt_ids` has one per
     completion, and `shuffle_sequence_dict` permutes a 2-row tensor with a 4-row index - a
     device-side assert with no name attached.

So this smoke tests the path that avoids all three: the prompt is rendered to text *in the
dataset*, exactly as the server renders it, and TRL sees a plain string. There is no `tools=`
for TRL to re-derive, no `rollout_func` for it to mis-shape, and the tool call is executed
inside the reward - which is where the real policy will execute it anyway.

Prints one JSON line: what generation produced, what the reward saw, and the loss step.

    colabx -a <account> job start --name grpo-smoke - < labs/deep_grpo_smoke.py
"""

from __future__ import annotations

import json
import os
import pathlib

# The allocator holds whole segments; with a 15 GB card and a 128k vocabulary the difference
# between "fits" and "OOM" is often fragmentation, not size.
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

MODEL = "LiquidAI/LFM3-1.7B"
DATA = pathlib.Path("/content/deep-train.jsonl")
ROWS = 2
GENERATIONS = 2
MAX_NEW = 64


def load_rows() -> list[dict]:
    """The shortest rows, not the first ones.

    The forward pass materialises logits over every prompt token at once, and the vocabulary is
    128k wide: a 14k-token prompt asks the card for 30 GiB in a single tensor and the step dies
    before it starts. Picking short rows keeps the smoke a test of the plumbing.
    """
    rows = [json.loads(line) for line in DATA.read_text().splitlines() if line.strip()]
    rows.sort(key=lambda row: sum(len(str(m.get("content") or "")) for m in row["prompt"]))
    return rows[:ROWS]


def main() -> None:
    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import GRPOConfig, GRPOTrainer

    rows = load_rows()
    tools = rows[0].get("tools")
    kwargs = rows[0].get("chat_template_kwargs", {})

    tokenizer = AutoTokenizer.from_pretrained(MODEL, trust_remote_code=True, padding_side="left")
    model = AutoModelForCausalLM.from_pretrained(
        MODEL, dtype=torch.float16, device_map={"": 0}, trust_remote_code=True
    )

    # The same call the collector makes, so the bytes the model sees are the bytes the server
    # would have sent. This is the whole point of rendering here instead of letting TRL do it.
    texts = [
        tokenizer.apply_chat_template(
            row["prompt"],
            tools=row.get("tools") or tools,
            add_generation_prompt=True,
            tokenize=False,
            **kwargs,
        )
        for row in rows
    ]
    print(
        f"SMOKE rendered prompt_tokens={[len(tokenizer(t)['input_ids']) for t in texts]}",
        flush=True,
    )

    def reward(completions: list[str], **kwargs: object) -> list[float]:
        """Stand-in for the real one: does the turn end with a usable artifact?"""
        scores = []
        for completion in completions:
            text = completion if isinstance(completion, str) else str(completion)
            scores.append(1.0 if ("</tool_call>" in text or "[" in text) else 0.0)
            seen.append(text[:160])
        return scores

    seen: list[str] = []
    dataset = Dataset.from_dict({"prompt": texts})
    config = GRPOConfig(
        output_dir="/content/runs/grpo-smoke",
        max_steps=1,
        # TRL 1.17 refuses a generation batch smaller than the group: `generation_batch_size`
        # is derived from this, and a batch of 2 with G=4 means two samples per prompt.
        per_device_train_batch_size=GENERATIONS,
        gradient_accumulation_steps=1,
        num_generations=GENERATIONS,
        max_completion_length=MAX_NEW,
        temperature=1.0,
        # No KL term here: with a reference model every forward is paid twice, and the smoke is
        # about whether the step happens at all. The pilot keeps beta=0.04.
        beta=0.0,
        loss_type="dr_grpo",
        learning_rate=1e-5,
        logging_steps=1,
        save_strategy="no",
        report_to=[],
        bf16=False,
        fp16=True,
        # The activations of a 1.7B model at a 2k-token prompt do not fit beside its weights on a
        # 15 GB card; checkpointing trades a second forward for the memory that makes the step fit.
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
    print("SMOKE stage=trainer-built", flush=True)
    stats = trainer.train()
    print(
        json.dumps(
            {
                "loss": stats.training_loss,
                "steps": stats.global_step,
                "samples": seen[:3],
                "peak_gpu_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
