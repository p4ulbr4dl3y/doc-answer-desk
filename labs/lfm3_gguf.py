"""Merge the plain LoRA into LFM3-1.7B and ship GGUF quantizations.

The adapter is small (16M trainable params), the base is not, so the merge happens where the
base already sits. Nothing here trains: `merge_and_unload` is a rank-16 matmul per module
(~5.5e10 FLOPs, seconds on any modern CPU), and quantizing 1.7B is memory-bound work, not GPU
work - two Colab cores are a bad place for inference, not for this.

Q8_0 is what we serve and evaluate on Apple Metal. Q4_K_M is what a CPU-only box gets: same
prompt, same refusals, ~1.1 GB resident instead of 1.9.

    python lfm3_gguf.py --adapter ~/lfm3-adapter --out ~/lfm3-gguf --quants Q8_0,Q4_K_M
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import time

BASE = "LiquidAI/LFM3-1.7B"
LLAMA_CPP = pathlib.Path.home() / "work/llama.cpp-conv"


def merge(base: str, adapter: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    target = out / "merged"
    if (target / "model.safetensors").exists():
        print(f"merged weights already at {target}")
        return target

    started = time.time()
    model = AutoModelForCausalLM.from_pretrained(
        base, dtype=torch.float16, device_map="cpu", trust_remote_code=True
    )
    model = PeftModel.from_pretrained(model, str(adapter)).merge_and_unload()
    model.save_pretrained(str(target), safe_serialization=True)
    AutoTokenizer.from_pretrained(base, trust_remote_code=True).save_pretrained(str(target))
    print(f"merged in {time.time() - started:.0f}s -> {target}")
    return target


def to_gguf(
    merged: pathlib.Path, out: pathlib.Path, llama_cpp: pathlib.Path, tag: str
) -> pathlib.Path:
    f16 = out / f"LFM3-1.7B-{tag}-F16.gguf"
    if f16.exists():
        print(f"f16 gguf already at {f16}")
        return f16
    started = time.time()
    subprocess.run(
        [
            sys.executable,
            str(llama_cpp / "convert_hf_to_gguf.py"),
            str(merged),
            "--outfile",
            str(f16),
            "--outtype",
            "f16",
        ],
        check=True,
    )
    print(
        f"converted in {time.time() - started:.0f}s -> {f16} ({f16.stat().st_size / 2**30:.2f} GiB)"
    )
    return f16


def bin_path(llama_cpp: pathlib.Path, name: str) -> pathlib.Path:
    """The build directory is named after what it targets (`build-metal`), and it has been renamed
    twice; the tool itself is what the caller means, so find it instead of hardcoding one name."""
    for build in ("build-metal", "build-m", "build"):
        candidate = llama_cpp / build / "bin" / name
        if candidate.exists():
            return candidate
    raise SystemExit(f"no {name} under {llama_cpp}/build*/bin")


def quantize(
    f16: pathlib.Path, quant: str, out: pathlib.Path, llama_cpp: pathlib.Path, tag: str
) -> pathlib.Path:
    target = out / f"LFM3-1.7B-{tag}-{quant}.gguf"
    if target.exists():
        print(f"{quant} already at {target}")
        return target
    started = time.time()
    subprocess.run(
        [
            str(bin_path(llama_cpp, "llama-quantize")),
            str(f16),
            str(target),
            quant,
        ],
        check=True,
    )
    size_gib = target.stat().st_size / 2**30
    print(f"{quant} in {time.time() - started:.0f}s -> {target} ({size_gib:.2f} GiB)")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(prog="lfm3_gguf", description=__doc__.splitlines()[0])
    parser.add_argument("--adapter", required=True, help="dir with adapter_model.safetensors")
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--out", required=True)
    parser.add_argument("--llama-cpp", default=str(LLAMA_CPP))
    parser.add_argument("--quants", default="Q8_0,Q4_K_M")
    parser.add_argument(
        "--tag", default="plain", help="names the files: LFM3-1.7B-<tag>-Q4_K_M.gguf"
    )
    parser.add_argument("--merge-only", action="store_true")
    args = parser.parse_args()

    out = pathlib.Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    llama_cpp = pathlib.Path(args.llama_cpp).expanduser()

    merged = merge(args.base, pathlib.Path(args.adapter).expanduser(), out)
    if args.merge_only:
        return 0
    f16 = to_gguf(merged, out, llama_cpp, args.tag)
    for quant in [q.strip() for q in args.quants.split(",") if q.strip()]:
        quantize(f16, quant, out, llama_cpp, args.tag)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
