"""One snapshot of a running SFT job, for the watchdog and for a human.

Runs on the Colab VM (`colabx exec snap.py`) and prints a single JSON line, so the caller never has
to parse progress bars or TQDM output. Everything the watchdog judges is here: the numbers, the age
of the metrics file (a frozen run and a finished run look identical otherwise), and how many samples
an eval actually wrote.

    RUN_DIR=/content/runs/plain-lfm3-v3 colabx exec labs/colab/snap.py
"""

from __future__ import annotations

import json
import os
import pathlib
import time

CONFIG_FILE = pathlib.Path("/content/run.env")


def load_config() -> None:
    """`colabx exec` forwards no environment either, so the same file that names the run to the
    trainer names it here. Without it the watchdog watched `runs/plain-lfm3-v3`, saw a directory
    that did not exist, and reported `step 0, stale -1` - which is not a failure it can act on."""
    if not CONFIG_FILE.exists():
        return
    for line in CONFIG_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_config()
BASE = pathlib.Path(os.environ.get("RUN_DIR", "/content/runs/plain-lfm3-v3"))


def total_steps() -> int:
    """Derived, not guessed. A hard-coded 304 from v3 followed a v4 run into its own snapshot: the
    watchdog then waits for a step that never comes and calls a healthy run unfinishable."""
    if os.environ.get("RUN_TOTAL"):
        return int(os.environ["RUN_TOTAL"])
    try:
        args = json.loads((BASE / "run.json").read_text())["args"]
        train = pathlib.Path(args["data"]) / "train.jsonl"
        rows = sum(1 for line in train.open() if line.strip())
        per_epoch = max(rows // (int(args["batch"]) * int(args["accum"])), 1)
        return int(per_epoch * float(args["epochs"]))
    except (OSError, KeyError, ValueError, TypeError):
        return 0


def rows(path: pathlib.Path) -> list[dict]:
    """Tolerant jsonl reader: a line being written right now must not crash the snapshot."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def checkpoints() -> list[str]:
    found = []
    for path in BASE.glob("checkpoint-*"):
        try:
            found.append((int(path.name.split("-")[1]), path.name))
        except (IndexError, ValueError):
            continue
    return [name for _, name in sorted(found)]


def main() -> int:
    total = total_steps()
    metrics = rows(BASE / "metrics.jsonl")
    samples = rows(BASE / "samples.jsonl")
    train = [row for row in metrics if row.get("loss") is not None]
    evals = [row for row in metrics if row.get("eval_loss") is not None]
    last = metrics[-1] if metrics else {}
    stale = -1.0
    if metrics:
        stale = (time.time() - (BASE / "metrics.jsonl").stat().st_mtime) / 60
    print(
        json.dumps(
            {
                "step": int(last.get("step") or 0),
                "total": total,
                "epoch": round(float(last.get("epoch") or 0), 3),
                "loss": last.get("loss"),
                "loss_trail": [row.get("loss") for row in train[-6:]],
                "eval_loss": evals[-1].get("eval_loss") if evals else None,
                # Relative to the evals in *this* file: a resume starts a fresh log, so counting
                # from step 0 flags a healthy run as broken.
                "eval_trail": [row.get("eval_loss") for row in evals[-6:]],
                "vram": last.get("peak_vram_gib"),
                "elapsed_min": last.get("elapsed_min"),
                "stale_min": round(stale, 1),
                "samples": len(samples),
                "sample_tail": samples[-2:],
                "checkpoints": checkpoints()[-4:],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
