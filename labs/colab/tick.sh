#!/bin/bash
# One look at the run, every half hour, that says whether the night is going well.
#
# Written for an unattended night: the only thing that must reach a sleeping operator is a run that
# has stopped or finished. Everything else is a line in the log.
#
# Exit codes:
#   0 = alive and moving
#   1 = the run finished, or it is broken in a way no retry will fix - wake the operator
#   2 = nothing is wrong except the last half hour (dead session, 503 capacity) - retry, stay quiet
#
# Freshness comes from the metrics file's own mtime, not from a field in its last line: the raw
# `metrics.jsonl` that `lfm3_sft.py` writes has no `stale_min` - that number is computed by
# `snap.py` for the watchdog - so reading it here quietly returned "nothing is wrong" forever.
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
RUN=${RUN:-plain-lfm3-v4}
RUN_DIR=${RUN_DIR:-/content/runs/$RUN}
say() { echo "[$(date +%H:%M)] $*"; }

STATUS=$(timeout 120 colabx status 2>/dev/null | tail -1)
ACCOUNT=$(python3 -c 'import json,sys;print((json.loads(sys.argv[1]).get("account") or {}).get("name") or "")' "$STATUS" 2>/dev/null)
SESSION=$(python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print(d.get("current") or "")' "$STATUS" 2>/dev/null)
python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print("session",list(d.get("live") or {}) or "none","account",(d.get("account") or {}).get("name"))' "$STATUS" 2>/dev/null \
  || say "session state unreadable: $(printf '%s' "$STATUS" | tail -c 120)"
# Address the session by name and account: a human logging into another profile moves colabx's
# "current" pointer, and a probe that follows it reports the wrong VM as dead. A string, not an
# array - bash 3.2 treats an empty array under `set -u` as an unbound variable and exits.
CXFLAGS=""
[ -n "$ACCOUNT" ] && CXFLAGS="-a $ACCOUNT"
[ -n "$SESSION" ] && CXFLAGS="$CXFLAGS -s $SESSION"

# One ssh round trip, and one retry: a single failed exec channel is not a dead VM. At 04:09 one
# failed probe made this script announce an abandoned run that was on step 165 and healthy.
probe() {
  timeout 200 colabx $CXFLAGS sh "
    tail -1 $RUN_DIR/metrics.jsonl 2>/dev/null
    echo '---mtime'
    stat -c %Y $RUN_DIR/metrics.jsonl 2>/dev/null || echo 0
    echo '---now'
    date +%s
    echo '---exit'
    cat /content/.colabx/jobs/resume/exit 2>/dev/null || echo none
    echo '---merged'
    test -d $RUN_DIR/merged && echo yes || echo no
    echo '---procs'
    ps -eo args | grep -c '[l]fm3_sft'
    echo '---disk'
    df -h /content | tail -1 | tr -s ' ' | cut -d' ' -f5
  " --timeout 150 2>/dev/null | python3 -c 'import json,sys;print(json.load(sys.stdin)["stdout"])' 2>/dev/null
}

PROBE=$(probe)
[ -z "$PROBE" ] && { sleep 45; PROBE=$(probe); }
if [ -z "$PROBE" ]; then
  say "VM answers nothing twice - the watchdog owns this, going quiet"
  exit 2
fi

field() { printf '%s\n' "$PROBE" | sed -n "/^---$1\$/,/^---/p" | sed -n '2p'; }
METRICS=$(printf '%s\n' "$PROBE" | sed -n '1p')
EXIT_CODE=$(field exit)
MERGED=$(field merged)
PROCS=$(field procs)
DISK=$(field disk)
MTIME=$(field mtime)
NOW=$(field now)
STALE=$(( (${NOW:-0} - ${MTIME:-0}) / 60 ))
[ "${MTIME:-0}" = 0 ] && STALE=0

# A job that exited is not a run that finished: at 06:13 a `ValueError` in `SFTConfig` read as
# "FINISHED merged=no job_exit=1", which is the same line a completed run would print. Only a
# `merged/` directory means the work is done.
if [ "$MERGED" = yes ]; then
  say "FINISHED merged=yes job_exit=${EXIT_CODE:-none}"
  printf '%s' "$METRICS" | python3 -c 'import json,sys
line = sys.stdin.read().strip()
if line:
    d = json.loads(line)
    print("last metrics: step", d.get("step"), "loss", d.get("loss"),
          "eval", d.get("eval_loss"), "elapsed_min", round(d.get("elapsed_min") or 0, 1))' 2>/dev/null
  exit 1
fi

if [ "${EXIT_CODE:-none}" != none ] && [ "$MERGED" != yes ]; then
  say "CRASHED job_exit=$EXIT_CODE and no merged model - read the job log"
  exit 1
fi

if [ "${PROCS:-0}" = 0 ]; then
  say "no training process and no merged model - the watchdog should restart it"
  exit 2
fi

printf '%s' "$METRICS" | python3 -c 'import json,sys
line = sys.stdin.read().strip()
if not line:
    print("no metrics line yet")
    raise SystemExit(0)
d = json.loads(line)
print("step", d.get("step"), "ep", d.get("epoch"), "loss", d.get("loss"),
      "eval", d.get("eval_loss"), "gn", d.get("grad_norm"),
      "vram", d.get("peak_vram_gib"), "elapsed_min", round(d.get("elapsed_min") or 0, 1))' 2>/dev/null

if [ "$STALE" -gt 20 ]; then
  say "metrics untouched for ${STALE} min - the run has stopped moving"
  exit 2
fi
say "healthy, metrics ${STALE} min old, disk ${DISK:-?} used"
exit 0
