#!/usr/bin/env bash
# One command that owns the deep SFT run across Colab's three-hour sessions.
#
#   bash labs/colab/deep_loop.sh &                 # 8 hours of supervision
#   CYCLES=96 SLEEP=300 bash labs/colab/deep_loop.sh
#
# Three questions per cycle, in this order:
#   1. Is the trainer process alive on the account that has the GPU? If not - a reclaim, a crash,
#      a probe that found no window - start again: `deep_sft.sh` uploads the code and the dataset,
#      and the trainer resumes from the last hub checkpoint.
#   2. Is it *moving*? A live process that has not written a metrics row for 25 minutes is stuck:
#      a wedged CUDA kernel, a dead upload thread, an NCCL retry. Liveness alone cannot tell that
#      from training, so the row age decides, and the process age keeps a fresh resume from being
#      judged by the previous session's file.
#   3. Otherwise ping the runtime - Colab culls idle sessions - and sleep.
#
# It never starts a second trainer: `deep_sft.sh` refuses when the card is busy, and this loop
# treats "busy" as "someone is training", not as a failure to retry in a tight loop.
set -uo pipefail

CYCLES=${CYCLES:-48}
SLEEP=${SLEEP:-600}
RUN=${RUN:-deep-sft}
ACC=${ACC:-oliver}
ACCOUNTS=${ACCOUNTS:-"$ACC kathryn alt default extra"}
STALL_MIN=${STALL_MIN:-25}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2}
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

finished() {
    # The trainer uploads `lora/` once, after `trainer.train()` returns; nothing else writes that
    # path. Without this check the loop reads "no trainer" on a completed run and starts it again,
    # which is a resume at the last step: minutes of upload and a second "final adapter" commit
    # every cycle, on a session that could be doing the eval instead.
    timeout 150 uv run python - "$HUB" <<'PY' 2>/dev/null | tail -1
import sys

from huggingface_hub import HfApi

files = HfApi().list_repo_files(sys.argv[1], repo_type="model")
print("yes" if "lora/adapter_config.json" in files else "no")
PY
}

probe() {
    # "alive <process age in minutes> <metrics row age in minutes>" or "dead 0 0".
    # `pgrep -f "lfm3_sft.py"` matches the shell that runs pgrep itself, because the pattern is
    # part of the command line of the shell that runs pgrep: the loop read "running" while the
    # card was idle. The
    # bracket makes the pattern absent from the command line that carries it.
    timeout 150 colabx -a "$1" sh 'pid=$(pgrep -f "lfm3_sft[.]py" | head -1)
now=$(date +%s)
if [ -n "$pid" ]; then
  started=$(stat -c %Y /proc/$pid 2>/dev/null || echo "$now")
  wrote=$(stat -c %Y /content/runs/deep-sft/metrics.jsonl 2>/dev/null || echo 0)
  age=$(( (now - started) / 60 ))
  # A fresh resume has not had a chance to write yet: a row older than the process is the
  # file of the previous session, not evidence that this one is stuck.
  if [ "$wrote" -lt "$started" ]; then row=$age; else row=$(( (now - wrote) / 60 )); fi
  echo "alive $age $row"
else
  echo "dead 0 0"
fi' --timeout 130 2>/dev/null \
        | uv run python -c 'import json,sys; print(json.load(sys.stdin).get("stdout","dead 0 0").strip())' \
        2>/dev/null || echo "dead 0 0"
}

for cycle in $(seq 1 "$CYCLES"); do
    read -r state alive_min row_min <<<"$(probe "$ACC")"
    if [ "$state" = "alive" ]; then
        if [ "${row_min:-0}" -ge "$STALL_MIN" ] && [ "${alive_min:-0}" -ge 20 ]; then
            echo "[$(date +%H:%M)] cycle $cycle: stalled (no metrics row for ${row_min}m), restarting"
            timeout 120 colabx -a "$ACC" sh 'pkill -f "lfm3_sft[.]py"' >/dev/null 2>&1
            sleep 60
            continue
        fi
        echo "[$(date +%H:%M)] cycle $cycle: running on $ACC (row ${row_min}m old)"
        ACC="$ACC" bash labs/colab/keepalive.sh
        sleep "$SLEEP"
        continue
    fi
    if [ "$(finished)" = "yes" ]; then
        echo "[$(date +%H:%M)] cycle $cycle: run finished (final adapter on the hub), stopping"
        exit 0
    fi
    echo "[$(date +%H:%M)] cycle $cycle: no trainer on $ACC, starting"
    started=""
    for account in $ACCOUNTS; do
        # `up` is idempotent on a live session and asks for a card when there is none.
        timeout 420 colabx -a "$account" up --gpu T4 --label deepsft >/dev/null 2>&1
        if ACC="$account" RUN="$RUN" bash labs/colab/deep_sft.sh; then
            started="$account"
            break
        fi
        echo "[$(date +%H:%M)] $account: did not start"
    done
    if [ -z "$started" ]; then
        echo "[$(date +%H:%M)] no window on any account this cycle"
    else
        ACC="$started"
        echo "[$(date +%H:%M)] started on $started"
    fi
    sleep "$SLEEP"
done
echo "[$(date +%H:%M)] loop done after $CYCLES cycles"
