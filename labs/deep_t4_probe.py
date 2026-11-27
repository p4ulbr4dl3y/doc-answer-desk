"""What a T4 can answer about the deep set without training anything.

Three questions, all of them cheap and all of them blocking:

  1. Does the render round-trip? `ids(prompt)` must be a prefix of `ids(prompt + completion)`,
     otherwise the loss is computed over a different prompt than the one that was rendered,
     and `completion_only_loss` masks the wrong tokens. The template has `{% generation %}`
     blocks and a `tools` section, so this is not a given.
  2. How long are the real rows on the real tokenizer? `p90 10.4k` came from an estimate, and
     `max_length` has to cover the tail without truncating the completion the loss lives on.
  3. What are prefill and decode throughput on a T4 at 1.7B? The GRPO budget is `rows x K x
     (P + D)` and `P`/`D` were the only unmeasured numbers in it.

    colabx -a jennifer exec labs/deep_t4_probe.py

Prints one JSON line.
"""

from __future__ import annotations

import json
import pathlib
import sys
import time

DATA = pathlib.Path("/content/deep-train.jsonl")
MODEL = "LiquidAI/LFM3-1.7B"
PROBE_ROWS = 24


def rows() -> list[dict]:
    return [json.loads(line) for line in DATA.read_text().splitlines() if line.strip()]


def template_report(tokenizer, data: list[dict]) -> dict:
    lengths: list[int] = []
    drifts: list[str] = []
    for row in data[:PROBE_ROWS]:
        kwargs = {"tokenize": False, **row.get("chat_template_kwargs", {})}
        tools = row.get("tools")
        prompt_text = tokenizer.apply_chat_template(
            row["prompt"], tools=tools, add_generation_prompt=True, **kwargs
        )
        full_text = tokenizer.apply_chat_template(
            row["prompt"] + row["completion"], tools=tools, add_generation_prompt=False, **kwargs
        )
        prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
        full_ids = tokenizer(full_text, add_special_tokens=False)["input_ids"]
        head = full_ids[: len(prompt_ids)]
        if head != prompt_ids:
            # Where they part says what the template added: a stray newline is survivable,
            # a moved tool block is not.
            cut = next(
                (i for i, (a, b) in enumerate(zip(head, prompt_ids, strict=False)) if a != b),
                min(len(head), len(prompt_ids)),
            )
            drifts.append(
                f"{row['meta']['id']}: split at {cut} "
                f"(prompt {len(prompt_ids)}, prefix-match {cut})"
            )
        lengths.append(len(full_ids))
    lengths.sort()
    return {
        "rows": min(PROBE_ROWS, len(data)),
        "prefix_drift": len(drifts),
        "drift_examples": drifts[:3],
        "tokens": {
            "p50": lengths[len(lengths) // 2],
            "p90": lengths[int(len(lengths) * 0.9) - 1],
            "max": lengths[-1],
        },
    }


def speed_report() -> dict:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(MODEL, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(
        MODEL, dtype=torch.float16, device_map={"": 0}, trust_remote_code=True
    ).eval()

    filler = tokenizer("Сведения о показателях за отчётный период. " * 200, return_tensors="pt")
    prefill_len = 1024
    ids = filler["input_ids"][:, :prefill_len].to("cuda")

    with torch.no_grad():
        # Warm-up: the first pass pays for lazy kernel compilation and CUDA context setup.
        model(input_ids=ids)
        torch.cuda.synchronize()
        started = time.perf_counter()
        model(input_ids=ids)
        torch.cuda.synchronize()
        prefill_s = time.perf_counter() - started

        started = time.perf_counter()
        out = model.generate(
            input_ids=ids,
            max_new_tokens=64,
            do_sample=False,
            min_new_tokens=64,
            pad_token_id=tokenizer.eos_token_id,
        )
        torch.cuda.synchronize()
        total_s = time.perf_counter() - started

    return {
        "prefill_tok_per_s": round(prefill_len / prefill_s),
        "decode_tok_per_s": round(64 / max(total_s - prefill_s, 1e-6)),
        "generated": int(out.shape[1] - ids.shape[1]),
        "peak_gpu_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
    }


def main() -> None:
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(MODEL, trust_remote_code=True)
    report: dict = {"data": template_report(tokenizer, rows())}
    if "--no-speed" not in sys.argv:
        try:
            report["speed"] = speed_report()
        except Exception as exc:  # a speed probe must not hide the template answer
            report["speed"] = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
