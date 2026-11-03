#!/bin/bash
# Watch cycle: never stop on a signal that was not meant for us.
#
# A killed child used to end the loop silently, which cost three hours of training time on
# 2026-11-02: `pkill -f recover_v3.sh` sent SIGTERM into the watchdog's own child, the loop saw a
# non-zero exit and `break`-ed, and nothing watched the run until someone asked. So the only reason
# to stop is watch.sh saying "needs a human" (exit 1); everything else is a retry.
#
#   RUN=plain-lfm3-v3 labs/colab/watch_loop.sh      # 48 cycles x 10 min = 8 h
#
# A failed attempt that is not a human matter (rc 2) sleeps RETRY_SLEEP and tries again: Colab hands
# out capacity in windows, and on 2026-11-04 the loop quit on the first "no GPU on any account"
# while three of five accounts were merely out of T4 for a minute.
CYCLES=${CYCLES:-48}
SLEEP=${SLEEP:-600}
RETRY_SLEEP=${RETRY_SLEEP:-180}
HERE=$(dirname "$0")
for _ in $(seq 1 "$CYCLES"); do
  sleep "$SLEEP"
  bash "$HERE/watch.sh"
  rc=$?
  [ "$rc" -eq 0 ] && continue
  [ "$rc" -eq 2 ] && { echo "[$(date +%H:%M)] retry in ${RETRY_SLEEP}s"; sleep "$RETRY_SLEEP"; continue; }
  exit "$rc"
done
exit 0
