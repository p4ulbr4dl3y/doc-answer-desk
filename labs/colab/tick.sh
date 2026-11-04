#!/bin/bash
# One look at the run, every half hour, that says whether the night is going well.
#
# Written for an unattended night: the only thing that must reach a sleeping operator is a run that
# has stopped or finished. Everything else is a line in the log.
#
# Exit codes:
#   0 = alive and moving (or already known-finished-in-a-previous-tick)
#   1 = the run finished, or it is broken in a way no retry will fix - wake the operator
#   2 = nothing is wrong except the last half hour (dead session, 503 capacity) - retry, stay quiet
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
RUN=${RUN:-plain-lfm3-v4}
RUN_DIR=${RUN_DIR:-/content/runs/$RUN}
say() { echo "[$(date +%H:%M)] $*"; }

STATUS=$(timeout 120 colabx status 2>/dev/null | tail -1)
python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print("session",list(d.get("live") or {}) or "none","account",(d.get("account") or {}).get("name"))' "$STATUS" 2>/dev/null \
  || say "session state unreadable: $(printf '%s' "$STATUS" | tail -c 120)"

# One ssh round trip: the metrics line, the job's exit code and the merged model, in one question.
PROBE=$(timeout 200 colabx sh "
  tail -c 400 $RUN_DIR/metrics.jsonl 2>/dev/null | tail -1
  echo '---exit'
  cat /content/.colabx/jobs/resume/exit 2>/dev/null || echo none
  echo '---merged'
  test -d $RUN_DIR/merged && echo yes || echo no
  echo '---ps'
  ps -eo etime,args | grep -c '[l]fm3_sft'
" --timeout 150 2>/dev/null | python3 -c 'import json,sys;print(json.load(sys.stdin)["stdout"])' 2>/dev/null)

if [ -z "$PROBE" ]; then
  say "VM answers nothing - the watchdog owns this, going quiet"
  exit 2
fi

METRICS=$(printf '%s\n' "$PROBE" | sed -n '1p')
EXIT_CODE=$(printf '%s\n' "$PROBE" | sed -n '/^---exit$/,/^---merged$/p' | sed -n '2p')
MERGED=$(printf '%s\n' "$PROBE" | sed -n '/^---merged$/,/^---ps$/p' | sed -n '2p')
PROCS=$(printf '%s' "$PROBE" | tail -1)

# A finished run is the whole point of the night: say so once, loudly.
if [ "$MERGED" = yes ] || [ "${EXIT_CODE:-none}" != none ]; then
  say "FINISHED merged=$MERGED job_exit=${EXIT_CODE:-none}"
  printf '%s\n' "$METRICS" | python3 -c '
import json, sys
line = sys.stdin.read().strip()
if not line:
    raise SystemExit(0)
d = json.loads(line)
print("last metrics: step", d.get("step"), "loss", d.get("loss"), "eval", d.get("eval_loss"),
      "elapsed_min", round(d.get("elapsed_min") or 0, 1))
' 2>/dev/null
  exit 1
fi

if [ "${PROCS:-0}" = 0 ]; then
  say "no training process and no merged model - the watchdog should restart it"
  exit 2
fi

printf '%s\n' "$METRICS" | python3 -c '
import json, sys
line = sys.stdin.read().strip()
if not line:
    print("no metrics line yet")
    raise SystemExit(0)
d = json.loads(line)
step, total = d.get("step") or 0, d.get("total") or 0
evals = d.get("eval_trail") or []
print("step", step, "/", total, "ep", d.get("epoch"), "loss", d.get("loss"),
      "eval", [round(x, 5) for x in evals[-3:]] or "none",
      "vram", d.get("vram"), "elapsed_min", round(d.get("elapsed_min") or 0, 1),
      "stale_min", d.get("stale_min"))
' 2>/dev/null

# Freshness is the one number that separates "learning slowly" from "not learning".
STALE=$(printf '%s' "$METRICS" | python3 -c '
import json, sys
line = sys.stdin.read().strip()
print(int(json.loads(line).get("stale_min") or 0) if line else 0)
' 2>/dev/null || echo 0)
if [ "${STALE:-0}" -gt 25 ]; then
  say "metrics are ${STALE} min old - the run has stopped moving"
  exit 2
fi

# Disk is a real morning-ruiner: a full /content loses the checkpoint the hub has not taken yet.
DISK=$(timeout 120 colabx sh 'df -h /content | tail -1 | tr -s " " | cut -d" " -f5' --timeout 90 2>/dev/null \
  | python3 -c 'import json,sys;print(json.load(sys.stdin)["stdout"].strip())' 2>/dev/null)
say "healthy, disk ${DISK:-?} used"
exit 0
