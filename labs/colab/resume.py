"""Job script for the LFM3 SFT run: continues from the last hub checkpoint.

`colabx job start --name resume labs/colab/resume.py` - the local path, not `/content/...`. With
`FRESH=1` it starts a new run instead of resuming.

Why a wrapper and not a bare shell line: the dataset may have been wiped with the VM, and the run
must not start on a half-downloaded directory. The hyperparameters live here so a resume cannot
silently use different ones - which would corrupt the schedule.

`colabx job start` forwards no local environment, so on 2026-11-04 a launch with
`RUN=plain-lfm3-v4 FRESH=1` in front of it trained v3 resumed from step 225 instead: the values
never left the Mac and every default pointed at v3. The config therefore lives in a file that is
uploaded with the rest (`colabx put run.env /content/run.env`) and the first log line names it.

Environment (a file wins over the defaults, an already-exported variable wins over both):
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

CONFIG_FILE = pathlib.Path("/content/run.env")


def load_config() -> list[str]:
    """`KEY=VALUE` lines from the uploaded config; an exported variable is not overridden."""
    if not CONFIG_FILE.exists():
        return []
    loaded = []
    for line in CONFIG_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(f"{key}={value}")
    return loaded


LOADED = load_config()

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

    # `repo_type` defaults to "model", and a dataset lookup without it is a 401 that reads
    # like a bad token.
    snapshot_download(
        DATA_REPO, repo_type="dataset", local_dir=str(DATA_DIR), token=hf_token() or None
    )
    if not (DATA_DIR / "train.jsonl").exists():
        raise SystemExit(f"dataset pull produced no train.jsonl in {DATA_DIR}")


def main() -> int:
    print(
        f"CONFIG run={RUN} dir={RUN_DIR} data={DATA_DIR} repo={DATA_REPO} hub={HUB_REPO} "
        f"fresh={os.environ.get('FRESH') or '0'} max_len={os.environ.get('MAX_LEN', '5120')} "
        f"from_file={len(LOADED)} keys" + (f" ({', '.join(LOADED)})" if LOADED else ""),
        flush=True,
    )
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
    # Saving more often than evaluating is only legal without `load_best_model_at_end`. It costs
    # nothing that the pipeline needs: the merge takes the checkpoint `labs/lfm3_best.py` chooses
    # across all sessions, not the last one this process happened to reload.
    if os.environ.get("BEST_AT_END") == "0":
        argv += ["--no-best-at-end"]
    print("exec: " + " ".join(argv), flush=True)
    env = {**os.environ, "HF_TOKEN": hf_token(), "PYTHONUNBUFFERED": "1"}
    return subprocess.call(argv, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
