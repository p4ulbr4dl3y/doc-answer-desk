"""LoRA SFT for LFM3-1.7B on the plain answerer dataset. Runs on a CUDA box (Colab T4/L4).

Why this shape and not the notebook's: the notebook extracts JSON from 1-2 page documents;
our samples carry a retrieval window of ~21.5k characters in the prompt, and the answer is the
whole target. So packing is off, the loss is on the completion only - the model must learn to
answer from the window, not to copy the window - and the context is measured, not guessed
(p50 7908, p90 8936 tokens for the built dataset; 9216 covers all of it, 8192 would have cut
half the windows in half).

Two rules from the model card that decide the outcome:
  * `enable_thinking=False` - the answerer serves in non-reasoning mode, so the targets can
    only be non-reasoning too. The flag travels in the dataset column, not in this script.
  * targets are the model's own answers; we measure what it does, we do not invent a style.

Progress is a first-class output, not a tqdm bar: every log step appends loss, LR, gradient
norm, tokens/s and ETA to `metrics.jsonl`; every eval step samples answers to fixed validation
questions, so a look at `samples.jsonl` says whether the model learned to refuse, not just
whether the loss went down. Checkpoints are resumable - a T4 that dies at hour two must not
cost the epoch.

Colab ships torchao 0.10.0, which peft 0.21.2 refuses (`only versions above 0.16.0`); drop it
before training (`pip uninstall -y torchao`) - nothing here quantizes via torchao.

Usage on the GPU host:
    python lfm3_sft.py --data ~/plain-v1-trl --out ~/out --epochs 2 --merge
"""

from __future__ import annotations

import os

# A T4 has 14.56 GiB usable and a 128k-vocab head at 9k tokens; fragmentation alone was worth
# ~0.5 GiB in the first OOM. Must be set before torch initializes CUDA.
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

import argparse
import json
import pathlib
import time
from typing import Any

MODEL_ID = "LiquidAI/LFM3-1.7B"

# Cumulative SDPA kernel choices: the number that says whether the fast path is the one running.
ATTN_STATS = {"efficient": 0, "fallback": 0}

# `torchrun --nproc_per_node 2` starts two of these. Both run the callbacks, both write the
# history and both push, which turns one curve into two interleaved copies of itself and makes
# the Hub a race between ranks. Only the first rank owns the artifacts; the second trains.
IS_MAIN = os.environ.get("RANK", "0") == "0"

# Attention, the gated short convolutions and the MLP. `gate_proj` (the per-head output gate)
# is optional in the notebook and is not needed for a format/behaviour task.
LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "in_proj", "out_proj", "w1", "w2", "w3"]

SAMPLES = 3  # validation questions shown at every eval step; small on purpose


def read(path: pathlib.Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def append(path: pathlib.Path, row: dict[str, Any]) -> None:
    if not IS_MAIN:
        return
    with path.open("a", encoding="utf-8") as sink:
        sink.write(json.dumps(row, ensure_ascii=False) + "\n")
        sink.flush()


def hub_checkpoints(root: pathlib.Path) -> list[pathlib.Path]:
    """The checkpoints a pulled snapshot actually contains, oldest first.

    Rank 0 writes them into `out/hub`, rank 1 reads the same place after the marker appears.
    Deciding "what do we resume from" anywhere else is how the two ranks end up on different
    steps - the failure that killed the first run: rank 1 kept the literal `hub` and asked the
    trainer for a directory of that name.
    """
    if not root.is_dir():
        return []
    found = [path for path in root.glob("checkpoint-*") if path.is_dir()]
    return sorted(found, key=lambda path: int(path.name.split("-")[-1]))


def select_rows(
    rows: list[dict[str, Any]],
    lengths: list[int],
    max_length: int = 0,
    longest: int = 0,
    limit: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Keep what fits `max_length`, then either the `longest` of those or the first `limit`.

    Returns the rows and how many went over the window. `longest` exists for the probe: a run
    that dies on the worst sample should die in the probe and not at step 70, after the hub
    has already collected a checkpoint from a window that does not fit.
    """
    pairs = list(zip(rows, lengths, strict=True))
    kept = [(row, n) for row, n in pairs if not max_length or n <= max_length]
    dropped = len(pairs) - len(kept)
    if longest:
        kept = sorted(kept, key=lambda pair: pair[1], reverse=True)[:longest]
    elif limit:
        kept = kept[:limit]
    return [row for row, _ in kept], dropped


def length_report(tokenizer: Any, rows: list[dict[str, Any]], limit: int) -> dict[str, float]:
    """A truncated prompt silently teaches answering from half a window: measure it first."""
    per_row = []
    for row in rows:
        text = tokenizer.apply_chat_template(
            row["prompt"] + row["completion"],
            tokenize=False,
            add_generation_prompt=False,
            # The tool schema lands in the system prompt: measuring without it undercounts
            # every deep sample by the schema and hides a template that rejects the row.
            tools=row.get("tools"),
            **row["chat_template_kwargs"],
        )
        per_row.append(len(tokenizer(text, add_special_tokens=False)["input_ids"]))
    lengths = sorted(per_row)
    stats = {
        "p50": lengths[len(lengths) // 2],
        "p90": lengths[int(len(lengths) * 0.9)],
        "max": lengths[-1],
        "over": sum(1 for n in lengths if n > limit),
    }
    print(
        f"tokens: p50 {stats['p50']}, p90 {stats['p90']}, max {stats['max']}, "
        f"above max_length {stats['over']}/{len(lengths)}"
    )
    stats["lengths"] = lengths
    stats["per_row"] = per_row  # file order: `select_rows` ranks by it
    return stats


def make_callback(
    out: pathlib.Path,
    metrics_path: pathlib.Path,
    samples_path: pathlib.Path,
    tokenizer: Any,
    probes: list[dict[str, Any]],
    push: Any = None,
    holder: dict[str, Any] | None = None,
) -> Any:
    """Write progress to disk as it happens: metrics every log step, answers every eval."""
    import torch
    from transformers import TrainerCallback

    def sample(model: Any, probe: dict[str, Any], step: int) -> None:
        # `tools` is not decoration: without the schema the model invents parameter names
        # (`query`, `language`, `origin` - none of which the deployed tool accepts), and the
        # probe then reports a call shape the trainer never asked for. The deployed passes pass
        # the schema, so the probe must too.
        text = tokenizer.apply_chat_template(
            probe["prompt"],
            tools=probe.get("tools"),
            tokenize=False,
            add_generation_prompt=True,
            **probe["chat_template_kwargs"],
        )
        inputs = tokenizer(text, return_tensors="pt", add_special_tokens=False).to(model.device)
        with torch.no_grad():
            ids = model.generate(
                **inputs,
                max_new_tokens=200,
                do_sample=False,
                pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
            )
        answer = tokenizer.decode(ids[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True)
        append(
            samples_path,
            {
                "step": step,
                "reference": probe["meta"]["reference"],
                "variant": probe["meta"]["variant"],
                "expected": probe["completion"][0]["content"],
                "answer": answer.strip(),
            },
        )
        print(
            f"--- sample @{step} ({probe['meta']['variant']})\n{answer.strip()[:600]}", flush=True
        )

    class Progress(TrainerCallback):
        def __init__(self, push: Any = None, holder: dict[str, Any] | None = None) -> None:
            self.started = time.time()
            self.push = push
            # not `holder or {}`: an empty dict is falsy, and the copy would never be filled.
            self.holder = holder if holder is not None else {}

        def on_save(self, cfg: Any, state: Any, control: Any, **kw: Any) -> None:
            if self.push is None:
                return
            checkpoint = pathlib.Path(cfg.output_dir) / f"checkpoint-{state.global_step}"
            if checkpoint.is_dir():
                self.push(
                    checkpoint, f"step {state.global_step} loss {state.log_history[-1].get('loss')}"
                )

        def on_log(
            self, cfg: Any, state: Any, control: Any, logs: dict[str, Any] | None = None, **kw: Any
        ) -> None:
            if not logs or state.global_step == 0:
                return
            elapsed = max(time.time() - self.started, 1e-6)
            rate = state.global_step / elapsed
            row = {
                "step": state.global_step,
                "epoch": round(state.epoch or 0.0, 3),
                "loss": logs.get("loss"),
                "eval_loss": logs.get("eval_loss"),
                "lr": logs.get("learning_rate"),
                "grad_norm": logs.get("grad_norm"),
                "peak_vram_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)
                if torch.cuda.is_available()
                else None,
                "steps_per_s": round(rate, 4),
                "sdpa_efficient": ATTN_STATS["efficient"],
                "sdpa_fallback": ATTN_STATS["fallback"],
                "elapsed_min": round(elapsed / 60, 1),
                "eta_min": round((cfg.max_steps - state.global_step) / rate / 60, 1)
                if cfg.max_steps and cfg.max_steps > 0
                else None,
            }
            append(metrics_path, row)
            if not IS_MAIN:
                return
            print(
                f"step {row['step']} ep {row['epoch']} loss {row['loss']} eval {row['eval_loss']} "
                f"lr {row['lr']} |gn| {row['grad_norm']} vram {row['peak_vram_gib']}GiB "
                f"eta {row['eta_min']}m",
                flush=True,
            )

        def on_evaluate(
            self,
            cfg: Any,
            state: Any,
            control: Any,
            metrics: dict[str, Any] | None = None,
            **kw: Any,
        ) -> None:
            """Loss says the model fits; samples say it behaves."""
            # transformers 5 dropped `control.model` and the callback no longer carries the
            # model, so the trainer is handed in through the holder right after construction.
            if not IS_MAIN:
                return
            trainer = self.holder.get("trainer")
            model = getattr(trainer, "model", None)
            if model is None:
                print("sample skipped: callback has no model handle", flush=True)
                return
            model.eval()
            for probe in probes:
                try:
                    sample(model, probe, state.global_step)
                except Exception as exc:  # a failed sample is a missing log line, not a dead run
                    append(
                        samples_path,
                        {"step": state.global_step, "error": f"{type(exc).__name__}: {exc}"},
                    )
                    print(f"sample failed: {type(exc).__name__}: {exc}", flush=True)
            model.train()

    return Progress(push, holder)


def hub_pusher(repo: str, out: pathlib.Path) -> Any:
    """Upload each checkpoint as it lands; a reclaim must cost minutes, not the epoch.

    The checkpoints alone do not say whether the run is healthy: the loss curve, the probe
    answers and the config travel with them to `logs/`. `--resume hub` reads them back, so a
    second session continues the same curve instead of starting a new file at step 0 and the
    operator can read the progress while no session exists at all.

    Runs in a thread: a slow upload may not stall training, and a failed upload may not kill
    it - the local copy is the source of truth, the hub is the backup.
    """
    import threading

    from huggingface_hub import HfApi

    api = HfApi()
    lock = threading.Lock()
    state = {"thread": None}

    def run(path: pathlib.Path | None, label: str) -> None:
        try:
            api.create_repo(repo, repo_type="model", exist_ok=True, private=True)
            if path is not None:
                api.upload_folder(
                    folder_path=str(path),
                    repo_id=repo,
                    path_in_repo=path.name,
                    commit_message=label,
                )
            for name in ("metrics.jsonl", "samples.jsonl", "run.json"):
                log = out / name
                if not log.exists():
                    continue
                api.upload_file(
                    path_or_fileobj=str(log),
                    path_in_repo=f"logs/{name}",
                    repo_id=repo,
                    commit_message=label,
                )
            print(f"pushed {path.name if path else 'logs'} to {repo}", flush=True)
        except Exception as exc:  # the run keeps going: local checkpoints are complete
            print(f"push failed for {label}: {type(exc).__name__}: {exc}", flush=True)

    def push(path: pathlib.Path | None, label: str) -> None:
        if not IS_MAIN:
            return
        with lock:
            state["thread"] = threading.Thread(target=run, args=(path, label), daemon=False)
            state["thread"].start()

    def join() -> None:
        with lock:
            thread = state["thread"]
        if thread is not None:
            thread.join(timeout=1800)

    return push, join


def fast_attention() -> Any:
    """Ask SDPA for the memory-efficient kernel instead of letting it fall back to math.

    Measured on this T4 at 7680 tokens with a bool causal+window mask: the efficient kernel
    needs 0.47 GiB, the math fallback asks for 3.52 GiB of fp32 scores - and the math fallback
    is what the default chooser picked inside the trainer's backward, which is the OOM that
    kept 8192 out of reach. Forcing the kernel is a rounding difference, not a different
    computation, and the fallback stays: a shape the kernel refuses still gets an answer.
    """
    import torch
    import torch.nn.functional as F
    from torch.nn.attention import SDPBackend, sdpa_kernel

    original = F.scaled_dot_product_attention

    def wrapper(query: Any, key: Any, value: Any, *args: Any, **kw: Any) -> Any:
        if kw.pop("enable_gqa", False):
            # The memory-efficient kernel has no grouped-query variant: `enable_gqa=True` sends
            # SDPA to the math fallback, whose fp32 (heads, seq, seq) scores are 3.5 GiB at
            # 7680 tokens - the OOM. Expanding the four KV heads to sixteen costs 60 MB and is
            # the same arithmetic.
            repeat = max(query.shape[1] // key.shape[1], 1)
            key = key.repeat_interleave(repeat, dim=1)
            value = value.repeat_interleave(repeat, dim=1)
        if query.is_cuda and query.dtype in (torch.float16, torch.bfloat16):
            try:
                with sdpa_kernel(SDPBackend.EFFICIENT_ATTENTION):
                    out = original(query, key, value, *args, **kw)
                ATTN_STATS["efficient"] += 1
                return out
            except RuntimeError:
                ATTN_STATS["fallback"] += 1
                if ATTN_STATS["fallback"] <= 3:
                    print(
                        f"sdpa: efficient refused for {tuple(query.shape)}, "
                        f"mask {kw.get('attn_mask') is not None}, falling back",
                        flush=True,
                    )
        return original(query, key, value, *args, **kw)

    F.scaled_dot_product_attention = wrapper
    return ATTN_STATS


def sliced_trainer_class() -> Any:
    """SFTTrainer that only projects the completion tokens through the 128k-vocab head.

    The T4 has 14.56 GiB. A 12k-token window through `lm_head` is 3.1 GiB of logits plus a
    fp32 upcast for the cross-entropy - that is the OOM, not the model. LFM3's forward takes
    `logits_to_keep`, so the head sees ~80 completion tokens instead of the whole window and
    the peak drops by an order of magnitude. Loss normalisation follows the HF convention
    (`num_items_in_batch`) so gradient accumulation still averages per token.
    """
    import torch.nn.functional as F
    from trl import SFTTrainer

    class SlicedSFT(SFTTrainer):
        def compute_loss(
            self,
            model: Any,
            inputs: dict[str, Any],
            return_outputs: bool = False,
            num_items_in_batch: Any = None,
            **kw: Any,
        ) -> Any:
            inputs = dict(inputs)
            labels = inputs.pop("labels")
            length = inputs["input_ids"].shape[1]
            # A one-sample batch is never padded, so an all-ones mask carries no information -
            # and it is not free: it sends transformers' SDPA wrapper down the additive-mask
            # path, SDPA then refuses the memory-efficient kernel, and the math fallback
            # materialises an fp32 (heads, seq, seq) score matrix. At 8192 that is 4.00 GiB per
            # full-attention layer, which is exactly the allocation that made 8192 OOM.
            attention = inputs.get("attention_mask")
            if attention is not None and bool(attention.all()):
                inputs.pop("attention_mask")
            keep = int((labels != -100).sum(dim=1).max())
            keep = max(min(keep, length - 1), 1)
            # Causal shift: the logits at position p score the label at p + 1. Ask for one extra
            # position and drop the last, otherwise the model is trained to copy the token it is
            # looking at - a solution that reaches loss 0 on train *and* val and answers nothing.
            outputs = model(**inputs, logits_to_keep=keep + 1)
            logits = outputs.logits[:, -(keep + 1) : -1].float()
            target = labels[:, -keep:]
            loss = F.cross_entropy(
                logits.reshape(-1, logits.size(-1)), target.reshape(-1), ignore_index=-100
            )
            if num_items_in_batch:
                loss = loss * (target != -100).sum() / num_items_in_batch
            return (loss, outputs) if return_outputs else loss

    return SlicedSFT


def self_check_loss() -> None:
    """Pin the shift with two synthetic models before any GPU hour is spent.

    `copy` returns the token it is looking at, `next` returns the following token. Under a
    correct shift the copy model must score terribly and the next-token model must score ~0;
    under the same-position bug it is the other way round. There is no unit-test runner on the
    training box, so the invariant travels with the trainer.
    """
    import types

    import torch
    import torch.nn.functional as F

    share = sliced_trainer_class()

    class Stub:
        """offset 0 predicts the token it sees, offset 1 predicts the following token."""

        def __init__(self, offset: int) -> None:
            self.offset = offset

        def __call__(self, **kw: Any) -> Any:
            ids = kw["input_ids"]
            keep = int(kw["logits_to_keep"])
            seen = ids[:, -keep:]
            src = seen.roll(-1, dims=1) if self.offset else seen
            hot = F.one_hot(src.clamp(min=0), 64).float() * 40.0
            return types.SimpleNamespace(logits=hot)

    ids = torch.tensor([[1, 2, 3, 4]])
    labels = torch.tensor([[-100, -100, 3, 4]])
    common = {"input_ids": ids, "labels": labels}

    runner: Any = None  # compute_loss does not touch self; call it unbound
    copy_loss = float(share.compute_loss(runner, Stub(0), dict(common)))
    next_loss = float(share.compute_loss(runner, Stub(1), dict(common)))
    print(
        f"self-check: copy-model loss {copy_loss:.2f}, next-token loss {next_loss:.4f}", flush=True
    )
    assert next_loss < 0.01, f"shift is wrong: a perfect predictor scores {next_loss:.3f}"
    assert copy_loss > 5.0, f"shift is missing: a copy model scores {copy_loss:.3f}"

    captured: dict[str, Any] = {}

    class Watching(Stub):
        def __call__(self, **kw: Any) -> Any:
            captured.update(kw)
            return super().__call__(**kw)

    share.compute_loss(
        runner,
        Watching(1),
        {
            "input_ids": ids,
            "labels": labels,
            "attention_mask": torch.ones_like(ids),
        },
    )
    # An all-ones mask is not information, and transformers turns it into an additive mask that
    # costs the memory-efficient SDPA kernel: 4.00 GiB of fp32 scores at 8192 tokens.
    assert "attention_mask" not in captured, "an all-ones mask reached the model and will OOM 8k"
    print("self-check: all-ones attention_mask dropped", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="lfm3_sft", description=__doc__.splitlines()[0])
    parser.add_argument("--data", required=True, help="directory with train.jsonl, val.jsonl")
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default=MODEL_ID)
    parser.add_argument("--epochs", type=float, default=2.0)
    parser.add_argument("--max-length", type=int, default=9216)
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--accum", type=int, default=8)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--save-steps", type=int, default=100)
    parser.add_argument("--eval-steps", type=int, default=100)
    parser.add_argument(
        "--logging-steps",
        type=int,
        default=5,
        help="как часто писать строку в metrics.jsonl; 1 - когда шагов мало",
    )
    parser.add_argument(
        "--patience", type=int, default=3, help="early-stop evals without gain, 0 = off"
    )
    parser.add_argument(
        "--no-best-at-end",
        action="store_false",
        dest="best_at_end",
        help="uncouple save_steps from eval_steps; the best checkpoint is picked afterwards",
    )
    parser.add_argument(
        "--limit", type=int, default=0, help="keep only N train samples (smoke test)"
    )
    parser.add_argument(
        "--longest",
        type=int,
        default=0,
        help="probe instead of train: N longest samples that fit --max-length",
    )
    parser.add_argument(
        "--optim",
        default="adamw_torch",
        choices=("adamw_torch", "adamw_8bit", "adafactor"),
        help="8-bit Adam and Adafactor drop ~0.15 GiB of optimiser state; on a T4 that is a window",
    )
    parser.add_argument(
        "--no-fast-attn",
        action="store_false",
        dest="fast_attn",
        help="let SDPA pick, even when it picks the fp32 math kernel (see fast_attention)",
    )
    parser.add_argument("--max-steps", type=int, default=-1, help="stop after N optimizer steps")
    parser.add_argument(
        "--resume",
        default=None,
        help="checkpoint dir, 'true' for the last one in --out, or 'hub' to pull it",
    )
    parser.add_argument(
        "--push-to-hub",
        default=None,
        help="HF repo to receive every checkpoint (a T4 session is not forever)",
    )
    parser.add_argument("--keep", type=int, default=0, help="checkpoints to keep, 0 = all")
    parser.add_argument(
        "--qlora",
        action="store_true",
        help="4-bit base (T4 cannot hold the fp16 head over a 9k window)",
    )
    parser.add_argument("--merge", action="store_true", help="also write merged weights for GGUF")
    args = parser.parse_args()

    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer, EarlyStoppingCallback
    from trl import SFTConfig

    data = pathlib.Path(args.data).expanduser()
    out = pathlib.Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    metrics_path, samples_path = out / "metrics.jsonl", out / "samples.jsonl"

    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported(including_emulation=False)
    if torch.cuda.is_available():
        # T4 is SM75: no flash attention, and the math kernel materialises an (heads, seq, seq)
        # score matrix in fp32 - 3.5 GiB at 7680, which is the whole backward budget. The
        # memory-efficient kernel is the only backend that fits, and it changes the result by
        # rounding, not by logic.
        torch.backends.cuda.enable_flash_sdp(True)
        torch.backends.cuda.enable_mem_efficient_sdp(True)
        if args.fast_attn:
            fast_attention()
    dtype = torch.bfloat16 if use_bf16 else torch.float16
    device = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"
    bf16_ok = torch.cuda.is_bf16_supported(including_emulation=False)
    print(f"device={device} dtype={dtype} bf16_ok={bf16_ok} fp16={not use_bf16}")

    tokenizer = AutoTokenizer.from_pretrained(
        args.model, trust_remote_code=True, padding_side="left"
    )
    # The flag was declared and never read, so "T4 cannot hold the fp16 head over a 9k window"
    # was a comment about a path that did not exist: every run loaded fp16 and died in the
    # backward at 8192 tokens. Quantising the base is what makes 8k fit on 15 GB, and the adapter
    # still lands on the fp16 base at merge time, so serving is unchanged.
    quantization = None
    if args.qlora:
        from transformers import BitsAndBytesConfig

        quantization = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=dtype,
            bnb_4bit_use_double_quant=True,
        )
    model = AutoModelForCausalLM.from_pretrained(
        # No device_map="auto": accelerate then decides to "offload to the cpu" by leaving
        # parameters on the meta device, and the first backward dies with
        # `MmBackward0 returned an invalid gradient ... expected device meta but got cuda:0`.
        # One GPU, everything on it or nowhere.
        args.model,
        dtype=dtype,
        device_map={"": 0},
        trust_remote_code=True,
        **({"quantization_config": quantization} if quantization else {}),
    )
    if quantization is not None:
        from peft import prepare_model_for_kbit_training

        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    print(f"parameters: {model.num_parameters():,} qlora={args.qlora}")

    train_rows = read(data / "train.jsonl")
    val_rows = read(data / "val.jsonl")
    stats = length_report(tokenizer, train_rows, args.max_length)
    # Truncation cuts the completion, and the loss lives there: a cut sample teaches nothing
    # but noise. Drop it and say so.
    train_rows, dropped = select_rows(
        train_rows, stats["per_row"], args.max_length, args.longest, args.limit
    )
    if dropped:
        print(f"dropped {dropped} over-long samples")
    if args.longest:
        print(f"probe on the {len(train_rows)} longest samples that fit")
    if args.limit:
        val_rows = val_rows[: max(2, args.limit // 4)]
    probes = val_rows[:SAMPLES]
    print(f"train {len(train_rows)}, val {len(val_rows)}, probes {len(probes)}")

    def to_dataset(rows: list[dict[str, Any]]) -> Dataset:
        # `tools` travels with the row: the template renders the schema into the system
        # prompt, so a row trained without it teaches a model that has never seen the
        # tool definition it is asked to call.
        keep = ("prompt", "completion", "chat_template_kwargs", "tools")
        return Dataset.from_list([{key: row[key] for key in keep if key in row} for row in rows])

    peft_config = LoraConfig(
        r=args.rank,
        lora_alpha=args.rank * 2,
        lora_dropout=0.05,
        target_modules=LORA_TARGETS,
        task_type="CAUSAL_LM",
    )
    steps_per_epoch = max(len(train_rows) // (args.batch * args.accum), 1)
    planned = int(steps_per_epoch * args.epochs) if args.max_steps <= 0 else args.max_steps
    print(
        f"schedule: {steps_per_epoch} steps/epoch x {args.epochs} epochs = {planned} steps"
        + (f" (capped at {args.max_steps})" if args.max_steps > 0 else "")
    )

    config = SFTConfig(
        output_dir=str(out / "lora"),
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.accum,
        gradient_checkpointing=True,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_steps=max(1, int(0.03 * planned)),
        weight_decay=0.01,
        max_grad_norm=1.0,
        optim=args.optim,
        seed=args.seed,
        data_seed=args.seed,
        max_length=args.max_length,
        packing=False,
        completion_only_loss=True,
        bf16=use_bf16,
        fp16=not use_bf16,
        logging_steps=args.logging_steps,
        logging_first_step=True,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=args.keep or None,
        eval_strategy="steps",
        eval_steps=args.eval_steps,
        per_device_eval_batch_size=1,
        # `load_best_model_at_end` forces the saving interval to be a whole multiple of the eval
        # one, so eval every 25 steps means losing up to 23 minutes every time a session dies -
        # and on 4 November they died every 30 minutes. It buys nothing here: the best checkpoint is
        # chosen across *all* sessions afterwards by `labs/lfm3_best.py`, which reads every
        # `trainer_state.json`, and the merge takes that checkpoint explicitly.
        load_best_model_at_end=args.best_at_end and args.patience > 0,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        report_to=["tensorboard"],
        run_name=out.name,
    )
    self_check_loss()

    push = join = None
    if args.push_to_hub:
        push, join = hub_pusher(args.push_to_hub, out)
        print(f"checkpoints push to https://huggingface.co/{args.push_to_hub}", flush=True)

    holder: dict[str, Any] = {}
    callbacks = [make_callback(out, metrics_path, samples_path, tokenizer, probes, push, holder)]
    if args.patience > 0:
        callbacks.append(EarlyStoppingCallback(early_stopping_patience=args.patience))

    trainer = sliced_trainer_class()(
        model=model,
        args=config,
        train_dataset=to_dataset(train_rows),
        eval_dataset=to_dataset(val_rows),
        processing_class=tokenizer,
        peft_config=peft_config,
        callbacks=callbacks,
    )
    holder["trainer"] = trainer
    trainer.model.print_trainable_parameters()

    (out / "run.json").write_text(
        json.dumps(
            {
                "model": args.model,
                "args": vars(args),
                "tokens": stats,
                # What `440 steps` in the runner log and in the pulse mean. Without it the
                # status line printed a number from the previous dataset while the box was
                # already training the next one.
                "steps": {"planned": trainer.state.max_steps},
                "device": device,
                "dtype": str(dtype),
                "versions": {
                    k: __import__(k).__version__ for k in ("torch", "transformers", "trl", "peft")
                },
                "trainable": trainer.model.num_parameters(only_trainable=True),
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    resume = args.resume
    if resume in ("none", "null", "false", "", "fresh"):
        resume = None
    if push is not None:
        # Exercise the upload path on the first minute, not at step ten: a push bug that only
        # surfaces at the first checkpoint costs a session, a push bug that surfaces now costs
        # one line in the log.
        push(None, "run config")
    needs_pull = resume == "hub" and bool(args.push_to_hub)
    ready = out / "hub" / ".ready"
    if needs_pull and IS_MAIN:
        ready.unlink(missing_ok=True)
    if needs_pull and not IS_MAIN:
        # The second rank must not read a directory the first one is still writing: it waits for
        # the marker instead of downloading the same checkpoint into the same place at the same
        # time. A dead first rank leaves nothing to wait for, and a fresh start is not the answer
        # either - resuming from a different step than rank 0 trains a model against itself.
        deadline = time.time() + 900
        while not ready.exists() and time.time() < deadline:
            time.sleep(2)
        if not ready.exists():
            raise SystemExit("rank 0 не выложил чекпоинт за 15 минут: резюме не состоится")
    if needs_pull and IS_MAIN:
        from huggingface_hub import HfApi, hf_hub_download, snapshot_download

        # `None` means "the hub had nothing to offer", which is not the same as "use whatever
        # directory exists": a free Colab runtime is reused across sessions, and /content/runs
        # still holds the mirror of the previous run. v1.1 started on v1's checkpoint-40 that
        # way - a run on the fixed dataset silently carried the broken one's weights.
        pulled: pathlib.Path | None = None
        try:
            # Only the newest checkpoint: the repo holds every one of them, they are ~180 MB
            # each, and pulling nineteen of them to continue from the nineteenth wastes ten
            # minutes of a three-hour session on a relocation that happens often.
            names = HfApi().list_repo_files(args.push_to_hub, repo_type="model")
            steps = sorted(
                {
                    int(first.split("-")[1])
                    for first in (name.split("/")[0] for name in names)
                    if first.startswith("checkpoint-") and first.split("-")[1].isdigit()
                }
            )
            if steps:
                pulled = pathlib.Path(
                    snapshot_download(
                        args.push_to_hub,
                        local_dir=str(out / "hub"),
                        allow_patterns=[f"checkpoint-{steps[-1]}/*"],
                    )
                )
        except Exception as exc:  # a fresh repo is a fresh start, not a crash
            print(f"hub: no checkpoint to resume ({type(exc).__name__})", flush=True)
        # Logs belong to a checkpoint, not to a repository: pulling them on a fresh start splices
        # the previous run's loss (and its step count) into this one, and the pulse then reports
        # a step of a run that no longer exists. v1.1 hit exactly that after its first attempt.
        for name in ("metrics.jsonl", "samples.jsonl") if pulled else ():
            try:
                local = hf_hub_download(
                    args.push_to_hub, f"logs/{name}", local_dir=str(out / "hub")
                )
                (out / name).write_text(pathlib.Path(local).read_text())
            except Exception:
                # The same trap for the curve: a stale metrics.jsonl would splice the previous
                # run's loss into this one, and the pulse reads exactly that file.
                (out / name).unlink(missing_ok=True)
        print(f"pulled {pulled or 'nothing'} from the hub", flush=True)
        ready.parent.mkdir(parents=True, exist_ok=True)
        ready.write_text("ok", encoding="utf-8")
    # Both ranks read the same directory, so both continue from the same step: the branch above
    # decides who downloads, never what the run resumes from.
    keep = hub_checkpoints(out / "hub")
    if needs_pull:
        resume = str(keep[-1]) if keep else None
        print(f"resume from the hub: {resume or 'fresh start'}", flush=True)
    if resume == "true":
        checkpoints = sorted(
            (out / "lora").glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[1])
        )
        resume = str(checkpoints[-1]) if checkpoints else None
    if resume in ("none", "null", "false", "", "fresh"):
        resume = None
    print(f"resume: {resume or 'fresh start'}", flush=True)
    trainer.train(resume_from_checkpoint=resume or None)
    trainer.save_model(str(out / "lora"))
    print(f"adapter saved to {out / 'lora'}")
    if push is not None:
        push(out / "lora", "final adapter")

    if args.merge and args.qlora:
        # Merging into a 4-bit base is not supported; the adapter is a delta on bf16/fp16
        # weights, so the fp16 base is reloaded on CPU (12 GiB RAM) and the merge happens there.
        from peft import PeftModel

        print("merging adapter into the fp16 base on CPU", flush=True)
        base = AutoModelForCausalLM.from_pretrained(
            args.model, dtype=torch.float16, device_map="cpu", trust_remote_code=True
        )
        merged = PeftModel.from_pretrained(base, str(out / "lora")).merge_and_unload()
        merged.save_pretrained(str(out / "merged"))
        tokenizer.save_pretrained(str(out / "merged"))
        print(f"merged model saved to {out / 'merged'}")
        del merged, base
    elif args.merge:
        merged = trainer.model.merge_and_unload()
        merged.save_pretrained(str(out / "merged"))
        tokenizer.save_pretrained(str(out / "merged"))
        print(f"merged model saved to {out / 'merged'}")
    if join is not None:
        join()
        # The last push races the last eval: at `max_steps` the trainer saves and pushes before
        # `on_evaluate` has appended its probe answers, so the hub keeps a samples.jsonl one eval
        # short (measured: 3 of 6 probes on the v2 epoch). One more push closes the run complete.
        push(None, "final logs")
        join()
    print(f"metrics: {metrics_path}\nsamples: {samples_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
