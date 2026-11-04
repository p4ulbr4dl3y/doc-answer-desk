#!/bin/bash
# One watchdog cycle. Prints a snapshot, judges the shape of the run, and recovers a lost session.
#
# Exit codes are a contract with watch_loop.sh, and that contract was violated on 2026-11-02: a
# successful recovery returned 1, the loop read "stop", and the run sat dead for three hours while
# everything looked fine. So:
#   0 = healthy, or recovered and worth watching again (the loop must continue)
#   2 = the attempt failed for a reason that retrying may fix (no Colab capacity, a dead runtime)
#   1 = the run is done or needs a human (the loop must stop and wake the operator)
#
# Crash checks are the easy half. The expensive failure was silent: the loss fell to 0.0008 and the
# eval loss to 0.0009 because the causal shift was missing, so the model learned to copy its input.
# Nothing crashed, the numbers looked perfect, and 1.5 h of T4 produced an adapter that answered
# nothing. The checks below look for the *shape* of that failure too: a loss too low to be real, a
# flat curve, an eval without samples, a frozen run.
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
RUN=${RUN:-plain-lfm3-v3}
RUN_DIR=${RUN_DIR:-/content/runs/$RUN}
export RUN_DIR

# A registered session that answers nothing is dead: without this timeout the probe itself hangs
# and the cycle never reaches its verdict.
recover() {
  echo "RECOVER $1 at $(date +%H:%M), rebuilding and resuming from the hub"
  RUN="$RUN" RUN_DIR="$RUN_DIR" labs/colab/recover.sh
  local rc=$?
  case "$rc" in
    0) echo "RECOVERED at $(date +%H:%M); watch resumes next cycle"; return 0 ;;
    2) echo "RETRY recovery could not get a working GPU at $(date +%H:%M); the loop will try again"; return 2 ;;
    *) echo "FATAL recovery failed at $(date +%H:%M) with $rc - this needs a human"; return 1 ;;
  esac
}

# Which account holds the session, not which account the CLI happens to be pointing at. A session on
# `pb` addressed through the current account `alt` answers `exit_code 127` with empty output, which
# this script used to read as "the session is gone" - and then tore down a healthy T4 that had just
# started training. Ask the registry where the session actually is.
CXFLAGS=$(bash labs/colab/who.sh) || CXFLAGS=""
if [ -z "$CXFLAGS" ]; then
  recover "no live session on any account"; exit $?
fi

if ! timeout 150 colabx $CXFLAGS sh 'true' --timeout 90 >/dev/null 2>&1; then
  recover "session gone"; exit $?
fi

SNAP=$(timeout 300 colabx $CXFLAGS exec --timeout 240 labs/colab/snap.py 2>/dev/null | python3 -c \
  'import json,sys;print(json.load(sys.stdin)["stdout"])' 2>/dev/null)
# A snapshot that cannot be read is a VM that is not answering - the same class as a dead session,
# and it used to wake the operator as if the run itself had broken.
[ -z "$SNAP" ] && { recover "snapshot failed"; exit $?; }
printf '[%s] %s\n' "$(date +%H:%M)" "$SNAP"

# A live session with a frozen run is a different failure from a dead session: the process died
# (OOM, killed job) while the GPU is still ours. Restarting is cheap and idempotent because the job
# resumes from the hub. But "frozen" and "finished" look identical from the metrics file, and
# restarting a finished run cost an hour of free T4 and pushed checkpoints nobody will load - so ask
# the run itself first: a merged model or an exit code means it is over, not stuck.
STALE=$(printf '%s' "$SNAP" | python3 -c 'import json,sys;print(int(json.load(sys.stdin)["stale_min"]))' 2>/dev/null || echo 0)
if [ "$STALE" -gt 20 ]; then
  STATE=$(colabx $CXFLAGS sh "test -d $RUN_DIR/merged && echo finished || cat /content/.colabx/jobs/resume/exit 2>/dev/null || echo running" --timeout 120 2>/dev/null | tail -c 40)
  case "$STATE" in
    *finished*) echo "DONE run is finished (merged model present); not restarting"; exit 1 ;;
    *[0-9]*) echo "DONE job exited with code $(printf '%s' "$STATE" | tr -dc 0-9); not restarting"; exit 1 ;;
  esac
  echo "RESTART run frozen for ${STALE} min with no exit and no merged model; starting a resume job"
  RUN="$RUN" RUN_DIR="$RUN_DIR" colabx $CXFLAGS job start --name resume labs/colab/resume.py 2>&1 | tail -1
  exit 0
fi

python3 - "$SNAP" <<'PY'
import json
import sys

s = json.loads(sys.argv[1])
step, total = s["step"], s["total"]
loss, trail, evals = s["loss"], s["loss_trail"], s["eval_trail"]
bad = []

if step >= total:
    print(f"DONE training finished at {step}/{total}; samples {s['samples']}, "
          f"checkpoints {len(s['checkpoints'])}")
    sys.exit(1)
if s["stale_min"] > 20:
    bad.append(f"metrics frozen for {s['stale_min']:.0f} min at step {step}")
if loss is not None and (loss != loss or abs(loss) == float("inf")):
    bad.append(f"loss is {loss} at step {step}")
if evals and evals[-1] < 0.02:
    bad.append(f"eval_loss {evals[-1]:.5f} is too low to be real (copy collapse)")
if loss is not None and step >= 50 and loss < 0.05:
    bad.append(f"train loss {loss:.5f} at step {step} (copy collapse)")
if step >= 75 and len(trail) >= 5 and max(trail[-5:]) - min(trail[-5:]) < 0.02:
    bad.append(f"loss flat at {trail[-1]:.3f} over the last 5 logs")
expected = len(evals) * 3
# A sample is appended after the eval it belongs to, so a snapshot taken mid-eval sees two of
# three and calls a healthy sampler broken. Only judge a file that has had a moment to settle.
if expected > 0 and s["samples"] < expected and s["stale_min"] > 2:
    bad.append(f"samples.jsonl has {s['samples']} entries after {step} steps: sampler broken")

if bad:
    print("ANOMALY " + " | ".join(bad))
    for item in s["sample_tail"]:
        print(f"  sample step {item.get('step')} {item.get('variant')}: {item.get('text')}")
    sys.exit(1)
sys.exit(0)
PY
