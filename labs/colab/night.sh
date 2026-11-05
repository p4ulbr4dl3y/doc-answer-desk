#!/bin/bash
# The night shift: a pulse every half hour plus the few actions that are safe without a human.
#
# The rule this file follows is the one the runs taught: **an action that can be taken back is
# automated, an action that cannot is not**. Flipping `FRESH` 1 -> 0 is not take-backable in one
# direction (a resumed run that starts over loses hours) and is therefore exactly the thing worth
# automating - it protects progress that already exists. Killing a broken run is take-backable,
# because `recover.sh` restarts from the last hub checkpoint. Starting a second watchdog is neither,
# so it happens only when `pgrep` says there is none.
#
# What it does NOT do: judge losses, decide checkpoints, edit the dataset, touch the prompt. Those are
# decisions with reasons, and a script cannot write the reason.
#
#   CYCLES=16 SLEEP=1800 bash labs/colab/night.sh
#
# Exit codes: 0 the run finished or the cycles ran out, 1 a human must look.
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

CYCLES=${CYCLES:-16}
SLEEP=${SLEEP:-1800}
RUN=$(sed -n 's/^RUN=//p' labs/colab/run.env)
LOG=$HOME/.cache/ocrrag/lfm3/night-$RUN.log
mkdir -p "$(dirname "$LOG")"
say() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }

dead=0
for cycle in $(seq 1 "$CYCLES"); do
  sleep "$SLEEP"
  say "--- цикл $cycle/$CYCLES"
  bash labs/colab/pulse.sh 2>&1 | tee -a "$LOG"
  rc=$?

  # Finished: the trainer printed `train_runtime`. `after_training.sh` is already waiting for that
  # line and owns everything after it, so this loop is done.
  if [ "$rc" -eq 1 ]; then
    say "прогон $RUN закончен, дальнейшее — after_training.sh"
    exit 0
  fi

  if [ "$rc" -eq 2 ]; then
    dead=$((dead + 1))
    say "сессии нет ($dead подряд)"
    # Two dead pulses is not a reclaimed VM, it is a watchdog that gave up. The watch loop covers
    # 40 x 10 min; if it is gone and nobody is training, restart it once and say so.
    if [ "$dead" -ge 2 ] && ! pgrep -f 'colab/watch_loop.sh' >/dev/null 2>&1; then
      say "watchdog не найден — поднимаю заново"
      nohup env CYCLES=20 SLEEP=600 RETRY_SLEEP=300 bash labs/colab/watch_loop.sh \
        >>"$HOME/.cache/ocrrag/lfm3/watch-restart.log" 2>&1 &
      say "watchdog pid $!"
    fi
  else
    dead=0
  fi

  # A training step whose loss is nan teaches nothing, and six hours of it cost a night. The gradient
  # norm being nan is different: fp16 clipping turns an overflowing layer into `nan` while the loss
  # keeps descending, and 20 steps of that is noise, not a verdict. Only the loss decides.
  if grep -q "СТОП: loss nan" "$LOG" 2>/dev/null; then
    last=$(tail -40 "$LOG" | rg -c "СТОП: loss nan" || echo 0)
    if [ "${last:-0}" -ge 2 ]; then
      say "loss nan два пульса подряд — останавливаю job"
      FLAGS=$(bash labs/colab/who.sh 2>/dev/null)
      [ -n "$FLAGS" ] && timeout 180 colabx $FLAGS job kill --name resume >/dev/null 2>&1 && say "job убит"
      exit 1
    fi
  fi

  # `FRESH=1` belongs to the first launch only. The moment a checkpoint exists on the hub, a recovery
  # with `FRESH=1` would throw that checkpoint away and start from zero, so the file is corrected the
  # first time a checkpoint is visible. Atomic replace: the watchdog may read this file at any second.
  if grep -q '^FRESH=1$' labs/colab/run.env 2>/dev/null &&
    ! grep -q '^FRESH=0$' labs/colab/run.env 2>/dev/null; then
    ck=$(tail -6 "$LOG" | rg -o "чекопинтов на хабе: [0-9]+" | sed 's/.*: //' | tail -1)
    [ -z "$ck" ] && ck=$(tail -6 "$LOG" | rg -o "чекпоинтов: [0-9]+" | sed 's/.*: //' | tail -1)
    if [ "${ck:-0}" != "" ] && [ "${ck:-0}" -ge 1 ] 2>/dev/null; then
      python3 - <<'PY'
import pathlib
p = pathlib.Path("labs/colab/run.env")
text = p.read_text()
tmp = p.with_suffix(".env.tmp")
tmp.write_text(text.replace("\nFRESH=1\n", "\nFRESH=0\n"))
tmp.replace(p)
PY
      git add labs/colab/run.env >/dev/null 2>&1
      git -c user.name=yegor -c user.email=yegor@local commit -q -m "chore(colab): FRESH 0 after the first v7 checkpoint" >/dev/null 2>&1
      say "FRESH=1 -> 0 (чекпоинтов на хабе: $ck), коммит сделан"
    fi
  fi
done
say "циклы кончились"
exit 0
