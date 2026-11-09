"""The SFT v2 run itself: two cards, one epoch, checkpoints pushed as it goes.

A Kaggle session is capped at 12 hours and has no resume button, so the shape of the run is
decided by that and not by the recipe: one epoch over the mixed set (the `mix_copy` repeats
already give `refuse` x4 and `second-search` x3 exposure, so a second epoch would only repeat
the frequent families), `torchrun` over both T4s, and every checkpoint pushed to the Hub while
training runs - `--resume hub` then picks up where a dead session stopped.

Measured cost (`docs/experiments/2026-11-06-sft-window-probe.md`): ~205 tokens/s per card at
the v2 mix, 12.06 M tokens, so ~16 h on one card and ~9 h on two.

Nothing here decides what to train: `labs/deep_preflight.py` had to pass first, and the data
comes from `labs/deep_v2_rows.py build` unchanged.
"""

from __future__ import annotations

import json
import math
import os
import pathlib
import subprocess
import sys
import threading
import time

REPO = os.environ.get("REPO", "p4ulbr4dl3y/ocrrag-deep-env")
# Which dataset under the repo to train on. The answerer's set and the searcher's set have the
# same file names and different shapes, so the directory - not a copy of the kernel - chooses.
DATA = os.environ.get("DATA", "plain-v10-trl")
LENS = int(os.environ.get("LENS", "25856"))
EPOCHS = os.environ.get("EPOCHS", "1")
ACCUM = os.environ.get("ACCUM", "4")
LR = os.environ.get("LR", "2e-4")
RANK = os.environ.get("RANK", "16")
CARDS = int(os.environ.get("CARDS", "2"))
EVAL_STEPS = os.environ.get("EVAL_STEPS", "100")
# A smoke run is the only place where the step count is smaller than the logging interval, and
# a smoke that reports nothing measures nothing: one line per step, and the interval for a run
# that has two hundred steps can stay at the default.
LOGGING_STEPS = os.environ.get("LOGGING_STEPS", "1")
SAVE_STEPS = os.environ.get("SAVE_STEPS", "10")
HUB = os.environ.get("HUB", "p4ulbr4dl3y/ocrrag-lfm3-plain-v10-sft")
RESUME = os.environ.get("RESUME", "hub")  # a dead session resumes; the first one falls back
MAX_STEPS = os.environ.get("MAX_STEPS", "-1")
# A session is capped at 12 h and the step is 216 s, so one epoch does not fit: the run is cut
# into sessions that each end by themselves (`MAX_STEPS`) and continue from the checkpoint the
# previous one left on the Hub. Our own limit sits below the platform's, so the trainer is
# stopped by us - with a saved checkpoint - and not by a reclaim.
TRAIN_TIMEOUT = int(os.environ.get("TRAIN_TIMEOUT", "37000"))
EXTRA = os.environ.get("EXTRA", "")

ENV = pathlib.Path("/tmp/deep-env")
REPO_DIR = ENV / "repo"
WORK = pathlib.Path("/kaggle/working")
OUT = WORK / "sft-v2"
LOGS = WORK / "logs"
# Replaced by `sft_run.sh` at assembly time: a Kaggle kernel inherits no environment, so the
# credential travels in the text and has to be reissued once it has been exposed.
HF_TOKEN_LITERAL = "__HF_TOKEN__"
STARTED = time.time()


def sh(cmd: str, timeout: int = 3600, check: bool = True) -> str:
    """Run a command and keep its output: a run that dies silently reports nothing."""
    print(f"$ {cmd[:300]}", flush=True)
    done = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, timeout=timeout, executable="/bin/bash"
    )
    out = (done.stdout or "") + (done.stderr or "")
    print(out[-6000:], flush=True)
    if check and done.returncode != 0:
        raise SystemExit(f"exit {done.returncode}: {cmd[:200]}")
    return out


def run_stream(cmd: str, log_path: pathlib.Path, timeout: int = 40000) -> tuple[int, str]:
    """Run the trainer and forward its output as it appears.

    An eight hour session cannot report at the end: `capture_output` turns the live kernel log
    into a blank page and the first sign of a problem arrives with the bill. Every line lands in
    the log the moment the trainer writes it, and the file keeps the copy that gets parsed.
    """
    print(f"$ {cmd[:400]}", flush=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    kept: list[str] = []
    with log_path.open("w", encoding="utf-8") as sink:
        proc = subprocess.Popen(
            cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            executable="/bin/bash",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            sink.write(line)
            sink.flush()
            kept.append(line)
            del kept[:-4000]
            print(line.rstrip()[:500], flush=True)
            if time.time() - started > timeout:
                proc.kill()
                print(f"timeout: {timeout} s, killing the trainer", flush=True)
                break
        proc.wait()
    return proc.returncode or 0, "".join(kept)


def heartbeat(stop: threading.Event, every: int = 300) -> None:
    """A line every five minutes, so a quiet log means quiet training and not a dead kernel.

    The trainer prints every five optimizer steps, which is twelve minutes at this size; the pulse
    reads the same `metrics.jsonl` and adds the ETA, so progress is watchable from the Kaggle log
    and from the Hub without waiting for a checkpoint.
    """
    while not stop.wait(every):
        current = metrics()
        print(
            "PULSE "
            + json.dumps(
                {
                    "step": current.get("steps"),
                    "loss": current.get("loss_last"),
                    "eval": current.get("eval_loss"),
                    "tokens_per_s": current.get("tokens_per_s"),
                    "peak_vram_gib": current.get("peak_vram_gib"),
                    "s": round(time.time() - STARTED, 1),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )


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


def metrics() -> dict[str, object]:
    """What the trainer wrote, summarized: loss ends, memory, and the rate it actually held."""
    path = OUT / "metrics.jsonl"
    if not path.exists():
        return {"rows": 0}
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    train = [row for row in rows if row.get("loss") is not None]
    evals = [row for row in rows if row.get("eval_loss") is not None]
    # Seconds per step, measured as the gap between logged steps and nothing else. An earlier
    # version divided `step` by `steps_per_s` and produced -17.6 s and 684.0 s for the same run:
    # the rate is an average over the whole run so far, so the quotient jumps whenever the
    # averaging window moves, and eval rows have no rate at all.
    marks = [row["elapsed_min"] for row in train if row.get("elapsed_min") is not None]
    steps = [row["step"] for row in train if row.get("elapsed_min") is not None]
    evaluated = {row.get("step") for row in evals}
    per_step = [
        round((later - earlier) * 60 / max(late_step - early_step, 1), 1)
        for earlier, later, early_step, late_step in zip(
            marks, marks[1:], steps, steps[1:], strict=False
        )
        if later > earlier and early_step not in evaluated
    ]
    # A gap that begins right after an eval step holds that eval (10 min on 288 rows), not a
    # forward pass: on the v2 epoch such a gap read 132 s against a true median of 60 s. The
    # eval steps are known from their own rows, so the filter is exact instead of a threshold.
    return {
        "rows": len(rows),
        "steps": max((row.get("step") or 0 for row in rows), default=0),
        "loss_first": round(train[0]["loss"], 4) if train else None,
        "loss_last": round(train[-1]["loss"], 4) if train else None,
        "eval_loss": [round(row["eval_loss"], 4) for row in evals],
        "peak_vram_gib": next(
            (row["peak_vram_gib"] for row in reversed(rows) if row.get("peak_vram_gib")), None
        ),
        "per_step_s": per_step[-6:],
        "median_step_s": sorted(per_step)[len(per_step) // 2] if per_step else None,
        "tokens_per_s": round(LENS / per_step[-1], 1) if per_step and per_step[-1] else None,
        "sdpa_fallback": next((row.get("sdpa_fallback") for row in reversed(rows)), None),
    }


def main() -> int:
    for path in (ENV, REPO_DIR, WORK, LOGS, OUT):
        path.mkdir(parents=True, exist_ok=True)

    t = stage(
        "params",
        lens=LENS,
        epochs=EPOCHS,
        accum=ACCUM,
        lr=LR,
        cards=CARDS,
        hub=HUB,
        resume=RESUME,
        extra=EXTRA,
    )
    token()
    done("params", t)

    t = stage("fetch")
    download(["code.tgz", f"{DATA}/train.jsonl", f"{DATA}/val.jsonl"], ENV)
    sh(f"cd {REPO_DIR} && tar xzf {ENV}/code.tgz", timeout=600)
    counts = {
        name: sum(1 for _ in (ENV / DATA / name).open(encoding="utf-8"))
        for name in ("train.jsonl", "val.jsonl")
    }
    done("fetch", t, rows=counts)

    t = stage("packages")
    # The trainer's arguments are trl's arguments: the pin is the version, not a preference.
    sh(
        "pip install -q 'trl==1.17.1' 'transformers>=4.57' peft accelerate datasets "
        "huggingface_hub tensorboard; pip uninstall -y -q torchao || true",
        timeout=1800,
    )
    versions = sh('python -c "import torch,trl;print(torch.__version__, trl.__version__)"')
    done("packages", t, versions=versions.strip().splitlines()[-1][:120])

    t = stage("train")
    # One epoch over the mixed set, both cards, `accum` micro-batches each: the step count is a
    # property of the data, and passing it to the trainer is what turns `eta_min` on.
    # `floor`, not `ceil`: the trainer drops the rows that do not fit the window (9 of 1605
    # here), so the data already ends a step earlier than the file count suggests, and a
    # ceiling would ask for one step past the epoch. It prints its own `399 steps/epoch`
    # because it divides by `accum` alone - the dataloader it walks is already split per card.
    rows = counts["train.jsonl"]
    steps = math.floor(rows / max(1, CARDS * int(ACCUM))) * max(1, int(float(EPOCHS)))
    if MAX_STEPS != "-1":
        steps = int(MAX_STEPS)
    print(
        f"plan: {rows} строк, эффективный батч {CARDS * int(ACCUM)} → {steps} шагов; "
        f"{HUB} держит checkpoint каждые {SAVE_STEPS} шагов и logs/metrics.jsonl",
        flush=True,
    )
    cmd = (
        f"cd {REPO_DIR} && HF_TOKEN={token()} torchrun --nproc_per_node {CARDS} "
        f"--master_port 29500 labs/lfm3_sft.py "
        f"--data {ENV / DATA} --out {OUT} --max-length {LENS} "
        f"--epochs {EPOCHS} --batch 1 --accum {ACCUM} --lr {LR} --rank {RANK} "
        f"--save-steps {SAVE_STEPS} --eval-steps {EVAL_STEPS} --logging-steps {LOGGING_STEPS} "
        f"--keep 2 --patience 0 "
        f"--push-to-hub {HUB} --resume {RESUME} --max-steps {steps}"
    )
    if EXTRA:
        cmd += f" {EXTRA}"
    # The bar redraws itself with `\r` and a batch log keeps every redraw: the structured lines
    # and the pulse are the readable version of the same information.
    cmd = f"TQDM_DISABLE=1 {cmd}"
    stop = threading.Event()
    pulse = threading.Thread(target=heartbeat, args=(stop,), daemon=True)
    pulse.start()
    try:
        _, log = run_stream(cmd, LOGS / "train.log", timeout=TRAIN_TIMEOUT)
    finally:
        stop.set()
    summary = metrics()
    done("train", t, **summary)

    oom = "out of memory" in log.lower()
    crashed = "Traceback" in log or "Error" in log.splitlines()[-1:] if log else False
    verdict = {"ok": not oom and not crashed, "metrics": summary}
    print("RESULT " + json.dumps(verdict, ensure_ascii=False), flush=True)
    return 0 if not oom else 2


if __name__ == "__main__":
    sys.exit(main())
