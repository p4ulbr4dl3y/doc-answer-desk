"""Job script for the LFM3 SFT run: continues from the last hub checkpoint.

`colabx job start --name resume labs/colab/resume.py` - the local path, not `/content/...`. With
`FRESH=1` it starts a new run instead of resuming.

Why a wrapper and not a bare shell line: the dataset may have been wiped with the VM, and the run
must not start on a half-downloaded directory. The hyperparameters live here so a resume cannot
silently use different ones - which would corrupt the schedule.

Environment (defaults are the v3 run):
    RUN=plain-lfm3-v3        RUN_DIR=/content/runs/$RUN
    DATA_DIR=/content/plain-v1-trl-tok2   DATA_REPO=p4ulbr4dl3y/ocrrag-lfm3-plain-data-v2
    HUB_REPO=p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v3
    EPOCHS=2  BATCH=1  ACCUM=8  MAX_LEN=5120  LR=2e-4  RANK=16  PATIENCE=3  FRESH=0
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

RUN = os.environ.get("RUN", "plain-lfm3-v3")
RUN_DIR = os.environ.get("RUN_DIR", f"/content/runs/{RUN}")
DATA_DIR = pathlib.Path(os.environ.get("DATA_DIR", "/content/plain-v1-trl-tok2"))
DATA_REPO = os.environ.get("DATA_REPO", "p4ulbr4dl3y/ocrrag-lfm3-plain-data-v2")
TAG = RUN.rsplit("-", 1)[-1]
HUB_REPO = os.environ.get("HUB_REPO", f"p4ulbr4dl3y/ocrrag-lfm3-plain-lora-{TAG}")


def hf_token() -> str:
    path = pathlib.Path("/content/.hf_token")
    return path.read_text().strip() if path.exists() else os.environ.get("HF_TOKEN", "")


def ensure_dataset() -> None:
    """Pull the dataset from the hub if the VM lost it; a partial copy fails loudly instead."""
    if (DATA_DIR / "train.jsonl").exists():
        print(f"dataset: {DATA_DIR} present")
        return
    print(f"dataset: {DATA_DIR} missing, pulling {DATA_REPO}")
    from huggingface_hub import snapshot_download

    snapshot_download(DATA_REPO, local_dir=str(DATA_DIR), token=hf_token() or None)
    if not (DATA_DIR / "train.jsonl").exists():
        raise SystemExit(f"dataset pull produced no train.jsonl in {DATA_DIR}")


def main() -> int:
    ensure_dataset()
    argv = [
        sys.executable,
        "-u",
        "/content/labs/lfm3_sft.py",
        "--data",
        str(DATA_DIR),
        "--out",
        RUN_DIR,
        "--epochs",
        os.environ.get("EPOCHS", "2"),
        "--batch",
        os.environ.get("BATCH", "1"),
        "--accum",
        os.environ.get("ACCUM", "8"),
        "--max-length",
        os.environ.get("MAX_LEN", "5120"),
        "--lr",
        os.environ.get("LR", "2e-4"),
        "--rank",
        os.environ.get("RANK", "16"),
        "--eval-steps",
        os.environ.get("EVAL_STEPS", "25"),
        "--save-steps",
        os.environ.get("SAVE_STEPS", "25"),
        # Every checkpoint goes to the hub and none stays on disk: the VM is disposable and the
        # session dies without warning, so the hub is the only durable place a resume can read from.
        "--keep",
        "0",
        "--patience",
        os.environ.get("PATIENCE", "3"),
        "--push-to-hub",
        HUB_REPO,
        "--merge",
    ]
    if os.environ.get("FRESH") != "1":
        argv += ["--resume", "hub"]
    print("exec: " + " ".join(argv), flush=True)
    env = {**os.environ, "HF_TOKEN": hf_token(), "PYTHONUNBUFFERED": "1"}
    return subprocess.call(argv, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
