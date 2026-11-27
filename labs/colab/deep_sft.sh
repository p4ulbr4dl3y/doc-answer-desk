#!/usr/bin/env bash
# Start the deep-policy SFT run on a GPU host: pack the trainer, ship the dataset, launch.
#
#   bash labs/colab/deep_sft.sh                  # the run the plan calls for
#   ACC=... bash labs/colab/deep_sft.sh --qlora  # a 4-bit base, for a 16 GB card at 8192
#
# The dataset is built on the Mac (`labs/deep_sft.py`), because the traces are JSON and a GPU
# box that has to be restarted should not also have to rebuild them. Everything the job needs
# is uploaded first, so a lost session costs a relaunch and not a collection.
#
# Two ceilings decide the arguments, both measured on a T4 (14.56 GiB, no bf16):
#   4096 tokens fp16   28 s/step, 10.07 GiB peak
#   12288 tokens fp16  49 s/step,  7.58 GiB peak  - fits, and 98% of the rows
# The 12288 window only fits because the memory-efficient SDPA kernel is used: grouped-query
# attention (`enable_gqa`) is unsupported there and sends SDPA to the math fallback, whose fp32
# (heads, seq, seq) score matrix is 3.5 GiB at 7680 - the OOM that kept 8192 out of reach.
# `fast_attention()` in the trainer expands the KV heads and asks for the fast kernel; the
# `sdpa_fallback` column in metrics.jsonl says whether that is what actually ran.
#
# Which length actually fits is measured, not guessed: the job probes the longest samples that
# fit each candidate window before it commits, and walks down the ladder on an OOM. The probe
# costs a model load per attempt (~2 min) and saves a run that dies at step 70 after the hub has
# a checkpoint from a window the card cannot hold.
set -uo pipefail

DATA=${DATA:-$HOME/.cache/ocrrag/sft/dataset/deep-v1.1}
ACC=${ACC:-kathryn}
RUN=${RUN:-deep-sft}
# A free Colab runtime lives about three hours and is reclaimed without warning: on 5 Nov the
# first deep run died at step 12 of 190 and its checkpoints died with it. Pushing to the hub
# every save turns that into "relaunch and resume"; ten steps is eight minutes of a 49 s/step run.
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2}
# Coverage on the current dataset: 4096 - 64.3%, 6144 - 64.5%, 7680 - 74.7%, 8192 - 80.9%,
# 10240 - 94.1%. 6144 buys nothing, so the ladder skips it.
MAX_LENS=${MAX_LENS:-"12288 10240 8192 7680 4096"}
EPOCHS=${EPOCHS:-2}
EVAL_STEPS=${EVAL_STEPS:-25}
# Ten steps is ~8 minutes of a 49 s/step run, and every save pushes the checkpoint *and* the
# loss curve to the hub. Fifty would be half a session lost per reclaim.
SAVE_STEPS=${SAVE_STEPS:-10}
OPTIM=${OPTIM:-adamw_torch}
EXTRA=${EXTRA:-}

cd "$(dirname "$0")/../.." || exit 1

for file in train.jsonl val.jsonl; do
    if [ ! -f "$DATA/$file" ]; then
        echo "нет $DATA/$file - сначала: uv run python labs/deep_sft.py --traces ... --out $DATA" >&2
        exit 1
    fi
done

echo "== pack"
tar czf /tmp/labs-current.tgz labs || exit 1

echo "== upload"
timeout 900 colabx -a "$ACC" put /tmp/labs-current.tgz /content/labs-current.tgz --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" sh 'cd /content && rm -rf labs && tar xzf labs-current.tgz' --timeout 880 >/dev/null || exit 1
for file in train.jsonl val.jsonl; do
    timeout 900 colabx -a "$ACC" put "$DATA/$file" "/content/deep-data/$file" --timeout 880 >/dev/null || exit 1
done
if [ -n "${HF_TOKEN:-}" ]; then
    umask 077
    printf '%s' "$HF_TOKEN" > /tmp/hf_token
    timeout 300 colabx -a "$ACC" put /tmp/hf_token /content/.hf_token --timeout 280 >/dev/null || exit 1
    rm -f /tmp/hf_token
else
    echo "HF_TOKEN не задан: чекпойнты останутся только на карте" >&2
fi

echo "== gpu"
used=$(timeout 120 colabx -a "$ACC" sh 'nvidia-smi --query-gpu=memory.used --format=csv,noheader' --timeout 100 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("stdout","").strip())')
case "$used" in
    0*) echo "gpu free" ;;
    *) echo "GPU занят ($used) - погасите старую сессию: colabx -a $ACC down" >&2; exit 1 ;;
esac

echo "== start $RUN (windows: $MAX_LENS, epochs=$EPOCHS)"
cat > /tmp/deep-sft-job.py <<PY
import os
import subprocess
import sys

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
if os.path.exists("/content/.hf_token"):
    os.environ["HF_TOKEN"] = open("/content/.hf_token").read().strip()

LENS = "$MAX_LENS".split()
COMMON = [
    sys.executable, "/content/labs/lfm3_sft.py",
    "--data", "/content/deep-data",
    "--epochs", "$EPOCHS",
    "--optim", "$OPTIM",
]


def run(args, log_path):
    """Stream to the job log and keep a per-attempt file, so a failure has a body to read."""
    tail = []
    with open(log_path, "a", buffering=1) as fh:
        proc = subprocess.Popen(
            COMMON + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
        )
        for line in proc.stdout:
            fh.write(line)
            sys.stdout.write(line)
            tail = (tail + [line])[-30:]
        proc.wait()
    return proc.returncode, "".join(tail)


# A fresh Colab image has no trl, and torchao 0.10.0 makes transformers refuse to import.
# Without this the ladder read "ModuleNotFoundError: trl" as "the window does not fit" and
# walked all the way down to 4096 before giving up - a wrong answer bought with five minutes.
DEPLOY = ["-m", "pip", "install", "trl==1.17.1", "bitsandbytes"]
for attempt in range(1, 4):
    print(f"== deps ({attempt}/3)", flush=True)
    code = subprocess.call([sys.executable, *DEPLOY, "-q"])
    subprocess.call([sys.executable, "-m", "pip", "uninstall", "-y", "-q", "torchao"])
    check = subprocess.call(
        [
            sys.executable,
            "-c",
            "import trl, torch, transformers; from transformers import AutoModelForCausalLM",
        ]
    )
    if code == 0 and check == 0:
        break
    if attempt == 3:
        print("== deps will not install: this is not a memory problem", flush=True)
        sys.exit(1)


for length in LENS:
    print(f"== probe {length}", flush=True)
    code, tail = run(
        [
            "--out", f"/content/runs/probe-{length}",
            "--max-length", str(length),
            "--longest", "2",
            "--max-steps", "2",
            "--accum", "1",
            "--patience", "0",
            "--save-steps", "100000",
            "--eval-steps", "100000",
        ],
        f"/content/probe-{length}.log",
    )
    if code == 0:
        print(f"== {length} fits, training", flush=True)
        code, tail = run(
            [
                "--out", "/content/runs/$RUN",
                "--max-length", str(length),
                "--eval-steps", "$EVAL_STEPS",
                "--save-steps", "$SAVE_STEPS",
                # Save and eval would otherwise be locked to the same grid: "load_best_model_at_end"
                # forces a save to land on every eval. The best checkpoint is picked afterwards
                # by labs/lfm3_best.py across all sessions, so a cheap save every ten steps is
                # worth more than a resumed eval grid.
                "--no-best-at-end",
                "--push-to-hub", "$HUB",
                "--resume", "hub",
                *"$EXTRA".split(),
            ],
            "/content/run.log",
        )
        if code == 0:
            print(f"== done at {length}", flush=True)
            break
        if "out of memory" not in tail.lower():
            print(f"== run failed at {length} (exit {code}), not an OOM: stop", flush=True)
            sys.exit(code)
        print(f"== run hit an OOM at {length}, next window", flush=True)
    else:
        last = (tail.strip().splitlines() or ["<no output>"])[-1]
        if "out of memory" not in tail.lower():
            # A missing module, a broken dataset or a template error is not a smaller window:
            # walking the ladder would hide it and burn the session on probes.
            print(f"== probe {length} failed, not an OOM: {last}", flush=True)
            sys.exit(code)
        print(f"== {length} does not fit: {last}", flush=True)
else:
    print("== no window fits: inspect /content/probe-*.log", flush=True)
    sys.exit(1)
PY
timeout 120 colabx -a "$ACC" job start --name "$RUN" - < /tmp/deep-sft-job.py | tail -3

echo "== log"
echo "colabx -a $ACC sh 'tr \"\\r\" \"\\n\" < /content/.colabx/jobs/$RUN/out.log | tail -40'"
