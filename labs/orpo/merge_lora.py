"""Local script to merge trained LoRA adapter into Qwen3-1.7B base weights.

Downloads the trained LoRA adapter from Hugging Face Hub (or local directory),
merges adapter weights into the full model in float16, and saves the clean
merged model ready for llama.cpp / GGUF quantization.

Usage:
    uv run python labs/orpo/merge_lora.py \
        --adapter p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA \
        --base Qwen/Qwen3-1.7B \
        --out-dir models/merged/Qwen3-1.7B-DPO
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Merge LoRA adapter into Qwen3-1.7B base model.")
    parser.add_argument(
        "--adapter",
        default="p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA",
        help="HuggingFace repo ID or local path to trained LoRA adapter",
    )
    parser.add_argument(
        "--base",
        default="Qwen/Qwen3-1.7B",
        help="Base HuggingFace model ID",
    )
    parser.add_argument(
        "--out-dir",
        default="models/merged/Qwen3-1.7B-DPO",
        help="Target directory to save merged model",
    )
    parser.add_argument(
        "--hf-token",
        default="",
        help="HuggingFace token (falls back to HF_TOKEN env var)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    token = args.hf_token or os.environ.get("HF_TOKEN")

    print(f"=== Qwen3-1.7B LoRA Merge ===")
    print(f"Base model: {args.base}")
    print(f"LoRA adapter: {args.adapter}")
    print(f"Output directory: {args.out_dir}")

    try:
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer
    except ImportError as exc:
        print(f"Error importing merge dependencies: {exc}")
        print("Install with: uv add torch transformers peft accelerate")
        sys.exit(1)

    print("\n[1/3] Loading base model and tokenizer in float16...")
    tokenizer = AutoTokenizer.from_pretrained(args.base, token=token, trust_remote_code=True)
    base_model = AutoModelForCausalLM.from_pretrained(
        args.base,
        torch_dtype=torch.float16,
        device_map="auto" if torch.cuda.is_available() else "cpu",
        token=token,
        trust_remote_code=True,
    )

    print(f"\n[2/3] Loading and applying LoRA adapter from {args.adapter}...")
    model = PeftModel.from_pretrained(base_model, args.adapter, token=token)

    print("\n[3/3] Merging LoRA weights into base model...")
    merged_model = model.merge_and_unload()

    out_path = pathlib.Path(args.out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    print(f"Saving merged model to {out_path}...")
    merged_model.save_pretrained(str(out_path))
    tokenizer.save_pretrained(str(out_path))

    print(f"\n=== Merge complete! Saved to {out_path} ===")


if __name__ == "__main__":
    main()
