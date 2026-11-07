"""Does an SFT step at 24576 fit a T4, and what does it cost?

The window is a data decision - 12288 loses 27 of 44 `refuse` rows - but it is paid in VRAM, and
the answer used to be "T4 up to 12288". Two things changed since: `SlicedSFT` projects only the
completion tokens through the 128k head, and `fast_attention()` keeps SDPA on the memory-efficient
kernel. Both scale with the sequence linearly instead of quadratically, so 24576 may fit after all.

This kernel does not guess: it runs the real trainer (`labs/lfm3_sft.py`) on the real v2 dataset,
two optimizer steps per window, and reports what it saw - peak VRAM, seconds per step, which SDPA
kernel actually ran, and whether anything got cut. A window that fits in the estimate but does not
fit the card is the bug this probe exists to catch.

It needs no stand: no postgres, no llama.cpp, no search. Model, data, one trainer, three windows.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

REPO = os.environ.get("REPO", "p4ulbr4dl3y/ocrrag-deep-env")
LENS = [int(x) for x in os.environ.get("LENS", "24576 16384 12288").split()]
STEPS = int(os.environ.get("STEPS", "2"))
LONGEST = int(os.environ.get("LONGEST", "4"))
ROWS = int(os.environ.get("ROWS", "0"))  # 0 = the whole set; the coverage line stays honest
# Extra trainer flags for a controlled comparison (`EXTRA=--no-fast-attn`), not for training:
# a probe that cannot be varied measures one path and calls it the hardware.
EXTRA = os.environ.get("EXTRA", "")

ENV = pathlib.Path("/tmp/deep-env")
REPO_DIR = ENV / "repo"
WORK = pathlib.Path("/kaggle/working")
LOGS = WORK / "logs"
# Replaced by `probe.sh` with the real token at assembly time: a Kaggle kernel has no environment
# to inherit, so the credential has to travel in the text (and is therefore visible in the repo
# of the kernel - reissue it when it has been exposed).
HF_TOKEN_LITERAL = "__HF_TOKEN__"


def sh(cmd: str, timeout: int = 3600, check: bool = True) -> str:
    """Run a command and keep its output: a probe that dies silently reports nothing."""
    print(f"$ {cmd[:300]}", flush=True)
    done = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, timeout=timeout, executable="/bin/bash"
    )
    out = (done.stdout or "") + (done.stderr or "")
    print(out[-4000:], flush=True)
    if check and done.returncode != 0:
        raise SystemExit(f"exit {done.returncode}: {cmd[:200]}")
    return out


def stage(name: str, **fields: object) -> float:
    print("STAGE " + json.dumps({"stage": name, **fields}, ensure_ascii=False), flush=True)
    return time.time()


def done(name: str, started: float, **fields: object) -> None:
    payload = {k: v for k, v in fields.items() if v is not None}
    print(
        "DONE " + json.dumps({"stage": name, "s": round(time.time() - started, 1), **payload}),
        flush=True,
    )


def token() -> str:
    value = (os.environ.get("HF_TOKEN") or "").strip() or HF_TOKEN_LITERAL
    if value.startswith("__HF"):
        value = ""
    if not value:
        raise SystemExit("нет HF_TOKEN")
    return value


def download(patterns: list[str], dest: pathlib.Path) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=REPO,
        repo_type="dataset",
        local_dir=str(dest),
        allow_patterns=patterns,
        token=token(),
    )


def probe(lens: int) -> dict[str, object]:
    """One window: the longest rows that fit, two steps, whatever the trainer reports."""
    out = WORK / f"probe-{lens}"
    started = time.time()
    # Kaggle exposes both T4s to one process, `Trainer` then wraps the model in DataParallel, and
    # `SlicedSFT` refuses it by design. One card per probe: the question is per-card memory.
    cmd = (
        f"cd {REPO_DIR} && CUDA_VISIBLE_DEVICES=0 python -u labs/lfm3_sft.py "
        f"--data {ENV / 'data'} --out {out} "
        f"--max-length {lens} --longest {LONGEST} --max-steps {STEPS} --accum 1 "
        f"--save-steps 100 --eval-steps 100 --epochs 3"
    )
    if ROWS:
        cmd += f" --limit {ROWS}"
    if EXTRA:
        cmd += f" {EXTRA}"
    log = LOGS / f"probe-{lens}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = sh(cmd, timeout=3600, check=False)
    except subprocess.TimeoutExpired:
        text = "timeout"
    log.write_text(text, encoding="utf-8")
    metrics = out / "metrics.jsonl"
    rows = (
        [json.loads(line) for line in metrics.read_text().splitlines() if line.strip()]
        if metrics.exists()
        else []
    )
    last = rows[-1] if rows else {}
    # Two steps measure warmup: kernel autotuning and allocator growth land in step one, so a
    # mean over both is a mean over a transient. The deltas say whether the rate settled.
    elapsed = [row["step"] / row["steps_per_s"] for row in rows if row.get("steps_per_s")]
    per_step = [
        round(later - earlier, 1) for earlier, later in zip([0.0, *elapsed], elapsed, strict=False)
    ]
    oom = "out of memory" in text.lower() or "CUDA out of memory" in text
    cut = [line for line in text.splitlines() if "above max_length" in line]
    return {
        "lens": lens,
        "ok": bool(rows) and not oom,
        "s": round(time.time() - started, 1),
        "steps": len(rows),
        "peak_vram_gib": last.get("peak_vram_gib"),
        "s_per_step": round(1 / last["steps_per_s"], 1) if last.get("steps_per_s") else None,
        "per_step_s": per_step,
        "tokens_per_s": round(lens / per_step[-1], 1) if per_step and per_step[-1] else None,
        "sdpa_efficient": last.get("sdpa_efficient"),
        "sdpa_fallback": last.get("sdpa_fallback"),
        "oom": oom,
        "coverage": cut[-1].strip() if cut else None,
        "tail": text.strip().splitlines()[-1][:200] if text.strip() else None,
    }


def main() -> int:
    for path in (ENV, REPO_DIR, WORK, LOGS):
        path.mkdir(parents=True, exist_ok=True)

    t = stage("params", lens=LENS, steps=STEPS, longest=LONGEST, rows=ROWS or "all", extra=EXTRA)
    token()
    done("params", t)

    t = stage("fetch")
    download(["code.tgz", "data/train.jsonl", "data/val.jsonl"], ENV)
    sh(f"cd {REPO_DIR} && tar xzf {ENV}/code.tgz", timeout=600)
    sizes = {
        name: round(path.stat().st_size / 1024 / 1024, 1)
        for name in ("train.jsonl", "val.jsonl")
        if (path := ENV / "data" / name).exists()
    }
    done("fetch", t, mb=sizes)

    t = stage("packages")
    # The trainer's arguments are trl's arguments: the pin is the version, not a preference.
    sh(
        "pip install -q 'trl==1.17.1' 'transformers>=4.57' peft accelerate datasets "
        "huggingface_hub tensorboard; pip uninstall -y -q torchao || true",
        timeout=1800,
    )
    versions = sh('python -c "import torch,trl;print(torch.__version__, trl.__version__)"')
    done("packages", t, versions=versions.strip().splitlines()[-1][:120])

    results = []
    for lens in LENS:
        t = stage(f"probe-{lens}")
        result = probe(lens)
        results.append(result)
        done(f"probe-{lens}", t, **{k: v for k, v in result.items() if k != "lens"})

    print(
        "RESULT "
        + json.dumps({"ok": all(r["ok"] for r in results), "probes": results}, ensure_ascii=False),
        flush=True,
    )
    return 0 if all(r["ok"] for r in results) else 2


if __name__ == "__main__":
    sys.exit(main())
