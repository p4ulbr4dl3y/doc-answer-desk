#!/bin/bash
# From "the training run printed its last metric" to "the adapter is merged, quantised and scored",
# without a human watching the Colab tab.
#
# Two things this must get right, and neither is about training:
#
#   1. The watchdog has to die *before* the local chain starts. `watch.sh` sees a live session and a
#      run whose last checkpoint is on the hub, and a resumed job re-enters `trainer.train()` from
#      that checkpoint - so a finished run comes back for its last six steps and, worse, its
#      completion is reported twice. Killing it first makes "finished" a one-way door.
#   2. `lfm3_finish.sh` merges and scores on this Mac, so it is the only slow part that cannot be
#      recovered by a Colab retry. Every step is timed out; a hang is a failure, not a mystery.
#
#   WATCHDOG=29869 TAG=v6 HUB=p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v6 bash labs/colab/after_training.sh
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

export WATCHDOG=${WATCHDOG:-}
TAG=${TAG:-v6}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-plain-lora-$TAG}
ROWS=${ROWS:-$HOME/.cache/ocrrag/sft/dataset/plain-v2-trl-v7/test.jsonl}
POLL=${POLL:-240}
TRIES=${TRIES:-30}
LOG=$HOME/.cache/ocrrag/lfm3/after-$TAG.log
mkdir -p "$(dirname "$LOG")"

say() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }

say "жду финиша $TAG (каждые ${POLL}с, до $((POLL * TRIES / 60)) мин)"
done=0
for _ in $(seq 1 "$TRIES"); do
  FLAGS=$(bash labs/colab/who.sh 2>/dev/null)
  if [ -z "$FLAGS" ]; then
    say "сессии нет; жду дальше"
    sleep "$POLL"
    continue
  fi
  # `train_runtime` is printed by the trainer once and only once per run, after the last step; the
  # progress bar's 100% is not a signal, because a resumed job starts its own bar from checkpoint N.
  # `rg -c` exits 1 and prints nothing when there is no match, which made the count look like a
  # malformed answer instead of a zero. The `|| echo 0` is the difference between "not yet" and
  # "unparseable".
  out=$(timeout 120 colabx $FLAGS sh \
    'tr "\r" "\n" < /content/.colabx/jobs/resume/out.log | (rg -c "train_runtime" || echo 0)' \
    --timeout 90 2>/dev/null)
  count=$(printf '%s' "$out" | sed -n 's/.*"stdout": *"\([0-9]*\)".*/\1/p')
  say "train_runtime ${count:-?}"
  if [ "${count:-0}" -ge 1 ] 2>/dev/null; then
    done=1
    break
  fi
  sleep "$POLL"
done
[ "$done" = 1 ] || { say "финиш не наступил за отведённое время — выхожу"; exit 1; }

if [ -n "$WATCHDOG" ]; then
  say "снимаю watchdog $WATCHDOG, чтобы прогон не поднялся заново"
  kill -TERM "$WATCHDOG" 2>/dev/null
  sleep 3
fi

say "лучший чекпоинт $HUB"
timeout 900 uv run python labs/lfm3_best.py --repo "$HUB" 2>&1 | tee -a "$LOG" | tail -4
rc=${PIPESTATUS[0]}
[ "$rc" = 0 ] || { say "lfm3_best вернул $rc"; exit 1; }

say "мерж, F16, Q8_0, Q4_K_M и два поведенческих прогона -> $TAG"
TAG="$TAG" HUB="$HUB" ROWS="$ROWS" timeout 7200 bash labs/lfm3_finish.sh 2>&1 | tee -a "$LOG" | tail -40
rc=${PIPESTATUS[0]}
say "lfm3_finish вернул $rc; полный лог $LOG"
exit "$rc"
