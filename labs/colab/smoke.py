"""Smoke the v4 run on the longest samples before paying for the whole schedule.

`--limit` takes the first rows of the file, and every one of them is shorter than the longest
sample, so it tests the pipeline and not the memory. Sorting by length first is the difference
between a smoke test and a prayer: OOM at step 400 costs an hour, OOM at step 1 costs five minutes.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

DATA_DIR = pathlib.Path(os.environ.get("DATA_DIR", "/content/plain-v2-trl"))
DATA_REPO = os.environ.get("DATA_REPO", "p4ulbr4dl3y/ocrrag-lfm3-plain-data-v4")
OUT = os.environ.get("OUT", "/content/runs/smoke")
MAX_LEN = os.environ.get("MAX_LEN", "7168")
TAKE = int(os.environ.get("TAKE", "4"))


def main() -> int:
    if not (DATA_DIR / "train.jsonl").exists():
        from huggingface_hub import snapshot_download

        snapshot_download(
            DATA_REPO,
            repo_type="dataset",
            local_dir=str(DATA_DIR),
            token=os.environ.get("HF_TOKEN"),
        )
    rows = [json.loads(line) for line in (DATA_DIR / "train.jsonl").read_text().splitlines()]
    rows.sort(key=lambda r: -sum(len(m["content"]) for m in r["prompt"]))
    work = pathlib.Path("/content/smoke-data")
    work.mkdir(exist_ok=True)
    for name in ("val", "test"):
        (work / f"{name}.jsonl").write_bytes((DATA_DIR / f"{name}.jsonl").read_bytes())
    with (work / "train.jsonl").open("w") as sink:
        for row in rows[:TAKE]:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
    longest = sum(len(m["content"]) for m in rows[0]["prompt"])
    print(f"smoke: {TAKE} longest samples, first is {longest} chars, max_length {MAX_LEN}")
    return subprocess.call(
        [
            sys.executable,
            "-u",
            "/content/labs/lfm3_sft.py",
            "--data",
            str(work),
            "--out",
            OUT,
            "--epochs",
            "1",
            "--max-steps",
            "3",
            "--batch",
            "1",
            "--accum",
            "1",
            "--max-length",
            MAX_LEN,
            "--eval-steps",
            "100",
            "--save-steps",
            "100",
            "--merge",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
