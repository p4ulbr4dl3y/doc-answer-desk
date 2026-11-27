#!/usr/bin/env bash
# Tail the training job's own log every few minutes and keep it locally.
#
# Twice now a run died and left nothing to read: `recover.sh` tears every account down before it
# rebuilds, so the VM - and with it `/content/.colabx/jobs/resume/out.log` - is gone before anyone
# asks why the session stopped answering. A watchdog that recovers correctly still destroys the
# evidence of what it recovered from.
#
# This observer only reads. It never recovers, never starts a job, never tears anything down, so it
# cannot fight the watchdog that does. Usage: tail_job.sh [SECONDS] [JOB]
set -u
INTERVAL="${1:-300}"
JOB="${2:-resume}"
OUT="$HOME/.cache/ocrrag/colab/jobtail-$(date +%Y%m%d).log"
cd "$(dirname "$0")/../.." || exit 1
mkdir -p "$(dirname "$OUT")"

while :; do
  CXFLAGS=$(bash labs/colab/who.sh) || CXFLAGS=""
  if [ -z "$CXFLAGS" ]; then
    printf '[%s] no live session, nothing to read\n' "$(date +%H:%M)" >>"$OUT"
  else
    # `job logs` is the supported read; an `exec` of `tail` needs one level of quoting per level of
    # shell and silently returns nothing when it is off by one (it did).
    TAIL=$(timeout 120 colabx $CXFLAGS job logs "$JOB" --bytes 4000 2>/dev/null)
    if [ -z "$TAIL" ]; then
      printf '[%s] job log unreadable on %s\n' "$(date +%H:%M)" "$CXFLAGS" >>"$OUT"
    else
      printf '[%s] %s\n%s\n' "$(date +%H:%M)" "$CXFLAGS" "$TAIL" >>"$OUT"
    fi
  fi
  sleep "$INTERVAL"
done
