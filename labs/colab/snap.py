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

BASE = pathlib.Path(os.environ.get("RUN_DIR", "/content/runs/plain-lfm3-v3"))
TOTAL = int(os.environ.get("RUN_TOTAL", "304"))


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
                "total": TOTAL,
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
