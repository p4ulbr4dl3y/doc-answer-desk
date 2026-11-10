"""Self-contained ORPO training script for Qwen3-1.7B on Google Colab T4 GPU.

Stack:
- Unsloth 4-bit QLoRA
- TRL ORPOTrainer (Odds Ratio Preference Optimization)
- Model: unsloth/Qwen3-1.7B (or unsloth/Qwen3-1.7B-bnb-4bit)
- Context window: max_seq_length=2048
- Merges LoRA adapter and exports Qwen3-1.7B-ORPO-Q4_K_M.gguf at the end.

Usage on Colab GPU:
    python labs/orpo/train_orpo_qwen3.py --data labs/orpo/data/orpo_pairs.jsonl
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import sys
from typing import Any

# Optimize CUDA allocator for T4 GPU memory fragmentation
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train Qwen3-1.7B with ORPO on Colab T4 GPU.")
    parser.add_argument(
        "--data",
        default="labs/orpo/data/orpo_pairs.jsonl",
        help="Path to preference dataset JSONL (prompt, chosen, rejected)",
    )
    parser.add_argument(
        "--model",
        default="unsloth/Qwen3-1.7B",
        help="Base model ID (e.g. unsloth/Qwen3-1.7B or unsloth/Qwen3-1.7B-bnb-4bit)",
    )
    parser.add_argument(
        "--max-seq-length",
        type=int,
        default=1600,
        help="Maximum sequence length (prompt + completion)",
    )
    parser.add_argument(
        "--load-in-4bit",
        action="store_true",
        default=True,
        help="Load model in 4-bit quantized mode for T4 VRAM efficiency",
    )
    # LoRA hyperparameters
    parser.add_argument("--lora-r", type=int, default=16, help="LoRA rank r")
    parser.add_argument("--lora-alpha", type=int, default=32, help="LoRA alpha")
    parser.add_argument("--lora-dropout", type=float, default=0.0, help="LoRA dropout")
    # ORPO/DPO hyperparameters
    parser.add_argument("--beta", type=float, default=0.1, help="Preference beta parameter")
    parser.add_argument("--lr", type=float, default=5e-5, help="Learning rate")
    parser.add_argument("--epochs", type=int, default=2, help="Number of training epochs")
    parser.add_argument("--batch-size", type=int, default=1, help="Per device train batch size")
    parser.add_argument("--grad-accum", type=int, default=8, help="Gradient accumulation steps")
    parser.add_argument("--optim", default="paged_adamw_8bit", help="Optimizer")
    parser.add_argument("--warmup-ratio", type=float, default=0.1, help="LR warmup ratio")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    parser.add_argument("--logging-steps", type=int, default=10, help="Log metrics every N steps")
    # Outputs and exports
    parser.add_argument(
        "--out-dir",
        default="outputs/qwen3-orpo",
        help="Directory to save training checkpoints and adapter",
    )
    parser.add_argument(
        "--export-dir",
        default="models/exported-orpo",
        help="Directory to export merged GGUF model",
    )
    parser.add_argument(
        "--export-name",
        default="Qwen3-1.7B-ORPO-Q4_K_M.gguf",
        help="Target filename for exported GGUF model",
    )
    parser.add_argument(
        "--hub-repo",
        default="",
        help="Optional HuggingFace Hub repo to push exported GGUF (e.g. p4ulbr4dl3y/Qwen3-1.7B-ORPO-GGUF)",
    )
    parser.add_argument(
        "--hf-token",
        default="",
        help="HuggingFace API token (falls back to HF_TOKEN env var)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate dataset formatting without loading weights or training (for CPU/CI check)",
    )
    return parser.parse_args()


def validate_dataset_dry_run(data_path: str) -> None:
    """Validate JSONL dataset structure offline without requiring GPU/Unsloth."""
    import json

    path = pathlib.Path(data_path)
    if not path.exists():
        raise FileNotFoundError(f"Dataset file not found: {path}")

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError(f"Dataset {path} is empty")

    print(f"[DRY-RUN] Validating dataset {path} ({len(rows)} samples)...")
    for idx, row in enumerate(rows):
        for key in ("prompt", "chosen", "rejected"):
            if key not in row:
                raise KeyError(f"Row {idx} missing required key: '{key}'")
            if not isinstance(row[key], str) or not row[key].strip():
                raise ValueError(f"Row {idx} key '{key}' must be a non-empty string")

        # Verify chosen and rejected are valid JSON with required keys
        for key in ("chosen", "rejected"):
            data = json.loads(row[key])
            for req in ("thinking", "refusal", "answer"):
                if req not in data:
                    raise KeyError(f"Row {idx} '{key}' missing required JSON field: '{req}'")

    print(f"[DRY-RUN] Verified {len(rows)} rows: all prompt/chosen/rejected keys and JSON schemas valid!")


def main() -> None:
    args = parse_args()

    if args.dry_run:
        validate_dataset_dry_run(args.data)
        return

    # GPU Imports
    try:
        import torch
        from datasets import load_dataset
        import unsloth
        from unsloth import FastLanguageModel, is_bfloat16_supported
        try:
            import trl.trainer.dpo_trainer
            if not hasattr(trl.trainer.dpo_trainer, "DataCollatorForPreference"):
                if hasattr(trl.trainer.dpo_trainer, "PreferenceCollator"):
                    trl.trainer.dpo_trainer.DataCollatorForPreference = trl.trainer.dpo_trainer.PreferenceCollator
            from unsloth import PatchDPOTrainer
            from trl import DPOTrainer, DPOConfig
            PatchDPOTrainer()
            use_dpo = True
        except (ImportError, AttributeError):
            from trl import ORPOConfig, ORPOTrainer
            use_dpo = False
    except ImportError as exc:
        print(f"Error importing GPU/Unsloth libraries: {exc}")
        print("Install dependencies with: pip install unsloth 'trl>=0.8.6' peft accelerate bitsandbytes")
        sys.exit(1)

    print(f"=== Qwen3-1.7B ORPO Training ===")
    print(f"Device: {torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU'}")
    print(f"Base model: {args.model}")
    print(f"Max sequence length: {args.max_seq_length}")
    print(f"Dataset: {args.data}")
    print(f"Parameters: beta={args.beta}, lr={args.lr}, epochs={args.epochs}, batch_size={args.batch_size}, grad_accum={args.grad_accum}")

    # 1. Load Model and Tokenizer via Unsloth
    print("\n[1/5] Loading model with FastLanguageModel...")
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.model,
        max_seq_length=args.max_seq_length,
        dtype=None,  # Auto detection: float16 on T4, bfloat16 on Ampere
        load_in_4bit=args.load_in_4bit,
    )

    # 2. Configure QLoRA PEFT model
    print("\n[2/5] Configuring QLoRA adapter...")
    target_modules = [
        "q_proj",
        "k_proj",
        "v_proj",
        "o_proj",
        "gate_proj",
        "up_proj",
        "down_proj",
    ]
    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_r,
        target_modules=target_modules,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=args.seed,
        max_seq_length=args.max_seq_length,
    )

    # 3. Load and Format Dataset
    print(f"\n[3/5] Loading dataset from {args.data}...")
    dataset = load_dataset("json", data_files=args.data, split="train")
    print(f"Dataset loaded: {len(dataset)} samples.")

    eos_token = tokenizer.eos_token or "<|im_end|>"

    def format_sample(sample: dict[str, Any]) -> dict[str, Any]:
        prompt_str = sample["prompt"]
        chosen_str = sample["chosen"]
        rejected_str = sample["rejected"]

        if not chosen_str.endswith(eos_token) and not chosen_str.endswith("<|im_end|>"):
            chosen_str = chosen_str + eos_token
        if not rejected_str.endswith(eos_token) and not rejected_str.endswith("<|im_end|>"):
            rejected_str = rejected_str + eos_token

        return {
            "prompt": prompt_str,
            "chosen": chosen_str,
            "rejected": rejected_str,
        }

    dataset = dataset.map(format_sample, batched=False)

    # 4. Initialize Trainer (DPO via Unsloth PatchDPOTrainer or ORPO)
    bf16_ok = is_bfloat16_supported()
    if use_dpo:
        print("\n[4/5] Initializing DPOTrainer with Unsloth PatchDPOTrainer...")
        dpo_config = DPOConfig(
            learning_rate=args.lr,
            beta=args.beta,
            lr_scheduler_type="cosine",
            max_length=args.max_seq_length,
            max_prompt_length=min(1450, args.max_seq_length - 128),
            per_device_train_batch_size=args.batch_size,
            gradient_accumulation_steps=args.grad_accum,
            num_train_epochs=args.epochs,
            optim=args.optim,
            fp16=not bf16_ok,
            bf16=bf16_ok,
            warmup_ratio=args.warmup_ratio,
            logging_steps=args.logging_steps,
            save_strategy="no",
            output_dir=args.out_dir,
            seed=args.seed,
            report_to="none",
        )
        trainer = DPOTrainer(
            model=model,
            ref_model=None,
            args=dpo_config,
            train_dataset=dataset,
            processing_class=tokenizer,
        )
    else:
        print("\n[4/5] Initializing ORPOTrainer...")
        orpo_config = ORPOConfig(
            learning_rate=args.lr,
            beta=args.beta,
            lr_scheduler_type="cosine",
            max_length=args.max_seq_length,
            max_prompt_length=min(1450, args.max_seq_length - 128),
            max_completion_length=512,
            per_device_train_batch_size=args.batch_size,
            gradient_accumulation_steps=args.grad_accum,
            num_train_epochs=args.epochs,
            optim=args.optim,
            fp16=not bf16_ok,
            bf16=bf16_ok,
            warmup_ratio=args.warmup_ratio,
            logging_steps=args.logging_steps,
            save_strategy="no",
            output_dir=args.out_dir,
            remove_unused_columns=False,
            seed=args.seed,
            report_to="none",
        )
        trainer = ORPOTrainer(
            model=model,
            train_dataset=dataset,
            tokenizer=tokenizer,
            args=orpo_config,
        )

    print("\nStarting Preference Alignment training...")
    trainer_stats = trainer.train()
    print("Training finished! Training statistics:", trainer_stats)

    # Save trained LoRA adapter
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Saving LoRA adapter to {out_dir}...")
    model.save_pretrained(str(out_dir))
    tokenizer.save_pretrained(str(out_dir))

    # 5. Merge LoRA and Export to GGUF
    print(f"\n[5/5] Merging LoRA and exporting GGUF model to {args.export_dir}...")
    export_dir = pathlib.Path(args.export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    target_gguf = export_dir / args.export_name

    try:
        model.save_pretrained_gguf(
            str(export_dir),
            tokenizer,
            quantization_method="q4_k_m",
        )
        # Verify and link/copy to expected filename
        gguf_candidates = list(export_dir.glob("*.gguf"))
        if gguf_candidates:
            matched = False
            for gf in gguf_candidates:
                if gf.name == args.export_name:
                    matched = True
                    break
            if not matched:
                # Rename the exported quantization file to target name
                for gf in gguf_candidates:
                    if "q4_k_m" in gf.name.lower():
                        shutil.copy(gf, target_gguf)
                        print(f"Copied {gf.name} -> {target_gguf.name}")
                        matched = True
                        break
            if target_gguf.exists():
                size_mb = target_gguf.stat().st_size / (1024 * 1024)
                print(f"Successfully exported: {target_gguf} ({size_mb:.1f} MB)")
            else:
                print(f"GGUF files in {export_dir}: {[f.name for f in gguf_candidates]}")
    except Exception as exc:
        print(f"Warning: save_pretrained_gguf encountered error: {exc}")
        print("Saving merged 16-bit model as fallback...")
        merged_16bit_dir = export_dir / "merged_16bit"
        model.save_pretrained_merged(str(merged_16bit_dir), tokenizer, save_method="merged_16bit")
        print(f"Merged 16-bit model saved to {merged_16bit_dir}")

    # Optional Push to HuggingFace Hub
    if args.hub_repo:
        hf_token = args.hf_token or os.environ.get("HF_TOKEN")
        print(f"\nPushing exported GGUF to Hugging Face Hub: {args.hub_repo}...")
        try:
            model.push_to_hub_gguf(
                args.hub_repo,
                tokenizer,
                quantization_method="q4_k_m",
                token=hf_token,
            )
            print(f"Successfully pushed to HF: https://huggingface.co/{args.hub_repo}")
        except Exception as exc:
            print(f"Warning: push_to_hub_gguf failed ({exc}). Trying huggingface_hub HfApi...")
            try:
                from huggingface_hub import HfApi
                api = HfApi(token=hf_token)
                api.create_repo(repo_id=args.hub_repo, repo_type="model", exist_ok=True)
                if target_gguf.exists():
                    api.upload_file(
                        path_or_fileobj=str(target_gguf),
                        path_in_repo=target_gguf.name,
                        repo_id=args.hub_repo,
                        repo_type="model",
                    )
                    print(f"Uploaded {target_gguf.name} via HfApi to https://huggingface.co/{args.hub_repo}")
            except Exception as hf_exc:
                print(f"Failed HfApi fallback upload: {hf_exc}")

    print("\n=== PIPELINE RUN COMPLETE ===")


if __name__ == "__main__":
    main()
