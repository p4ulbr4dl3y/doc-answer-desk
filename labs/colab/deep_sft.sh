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
#   4096 tokens fp16   4 s/step, 10.19 GiB peak  - runs
#   8192 tokens fp16   OOM in the backward         - needs --qlora (and then bf16)
#   16384 tokens       a 9.4 GiB score matrix      - 24 GB card only
set -uo pipefail

DATA=${DATA:-$HOME/.cache/ocrrag/sft/dataset/deep-v1}
ACC=${ACC:-kathryn}
RUN=${RUN:-deep-sft}
# A free Colab runtime lives about three hours and is reclaimed without warning: on 5 Nov the
# first deep run died at step 12 of 190 and its checkpoints died with it. Pushing to the hub
# every save turns that into "relaunch and resume", and a save every 25 steps is twelve minutes.
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v1}
MAX_LEN=${MAX_LEN:-4096}
EPOCHS=${EPOCHS:-2}
EVAL_STEPS=${EVAL_STEPS:-25}
SAVE_STEPS=${SAVE_STEPS:-25}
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

echo "== start $RUN (max_len=$MAX_LEN, epochs=$EPOCHS)"
cat > /tmp/deep-sft-job.py <<PY
import runpy
import sys

sys.path.insert(0, "/content")
sys.argv = [
    "lfm3_sft.py",
    "--data", "/content/deep-data",
    "--out", "/content/runs/$RUN",
    "--max-length", "$MAX_LEN",
    "--epochs", "$EPOCHS",
    "--eval-steps", "$EVAL_STEPS",
    "--save-steps", "$SAVE_STEPS",
    "--push-to-hub", "$HUB",
    "--resume", "hub",
    *"$EXTRA".split(),
]
runpy.run_path("/content/labs/lfm3_sft.py", run_name="__main__")
PY
timeout 120 colabx -a "$ACC" job start --name "$RUN" - < /tmp/deep-sft-job.py | tail -3

echo "== log"
echo "colabx -a $ACC sh 'tr \"\\r\" \"\\n\" < /content/.colabx/jobs/$RUN/out.log | tail -40'"
