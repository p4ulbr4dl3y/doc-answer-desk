#!/bin/bash
# Rebuild a reclaimed Colab session and continue the run from the last hub checkpoint.
#
# Two failures shaped this script:
#   * `failed to create session` looks identical for "the free T4 pool is full" and "this account's
#     accelerator quota is spent for the day". Retrying one account forever burns hours - so after
#     one pass over the accelerators, switch accounts. Each account has its own quota and token.
#   * `pkill` on this script killed the watchdog's child instead of the stuck run; do not kill it
#     from the outside, let watch.sh call it and judge the exit code.
#
# Exit codes are a contract with the loop:
#   0 = a session is up and the run is started
#   2 = the world is against us right now (no capacity, a runtime that answers nothing) - retry
#   1 = someone must look (wrong run config, deps that will not install, a broken checkout)
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
RUN=${RUN:-plain-lfm3-v3}
RUN_DIR=${RUN_DIR:-/content/runs/$RUN}
# mkdir is atomic and, unlike flock, exists on the Mac that runs this.
LOCK=/tmp/recover-$RUN.lock
[ -e "$LOCK" ] && [ ! -d "$LOCK" ] && rm -f "$LOCK"  # an old flock left a plain file here once
if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +30 2>/dev/null)" ]; then
    rmdir "$LOCK" 2>/dev/null
  fi
  mkdir "$LOCK" 2>/dev/null || { echo "[$(date +%H:%M)] recovery already running"; exit 0; }
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT
echo "[$(date +%H:%M)] session gone, recovering"

# A registered session can answer nothing at all: after a VM recycle `colabx status` still says
# live, and `put`/`sh` block for as long as the SSH channel takes to give up. On 2026-11-04 that
# hung recovery for fifteen minutes in the foreground with no output, twice. A recovery step that
# cannot finish is a failure, not a wait.
# Which account and session every following call must address travels in this string, not in
# colabx's global "current" pointer. At 03:32 a human logged into another account in the middle of a
# recovery, the pointer moved with them, and the next step ran against an unauthenticated profile -
# "account 'alt' is not authenticated" - which the watchdog read as a broken run.
#
# A string and not an array: this Mac runs bash 3.2, where expanding an empty array under `set -u`
# is a fatal error. That is how the watchdog died at 05:34 - the very first call, `down --all`, had
# no flags to pass, and "unbound variable" was reported as "a human is needed".
CXFLAGS=""
cx() { local limit=$1; shift; timeout "$limit" colabx $CXFLAGS "$@"; }

# A dead runtime stays registered as live and blocks `--new`, and a free account holds one GPU
# session at a time: a probe that succeeded on an account we then abandoned keeps that slot until it
# is stopped. On 4 November the rotation left an orphan behind on every account it touched, and the
# next attempts on those accounts answered `colab printed nothing` - which reads like an exhausted
# quota but is a session we left running. Tear down every account, every time.
teardown() {
  local acct
  for acct in $(cx 60 account ls 2>/dev/null | python3 -c 'import json,sys
d = json.load(sys.stdin)
print(" ".join(a["account"] for a in d["accounts"]))' 2>/dev/null); do
    CXFLAGS="-a $acct"
    cx 120 down --all >/dev/null 2>&1
  done
  CXFLAGS=""
}

UP_OK=0
teardown
ACCOUNTS="$(cx 60 account ls 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(" ".join(a["account"] for a in d["accounts"]))')"
# The account that worked last time goes first: a T4 that came up on `pb` ten minutes ago is far
# likelier to come up on `pb` again than on the four that just refused.
LAST="$(cat "$HOME/.cache/ocrrag/colab/last-account" 2>/dev/null || true)"
case " $ACCOUNTS " in
  *" $LAST "*) ACCOUNTS="$LAST $(printf '%s' "$ACCOUNTS" | tr ' ' '\n' | grep -vx "$LAST" | tr '\n' ' ')" ;;
esac
ACCOUNTS="$(printf '%s' "$ACCOUNTS" | tr -s ' ' | sed 's/ $//')"
echo "[$(date +%H:%M)] accounts: $ACCOUNTS"
for round in 1 2; do
  for acct in $ACCOUNTS; do
    CXFLAGS="-a $acct"
    for gpu in T4 L4 G4; do
      if cx 300 up --gpu "$gpu" --label lfm3 --new >/tmp/recover-$RUN.up 2>&1; then
        # `--new` names the session itself, so a name carried in from an earlier recovery points at
        # the dead runtime and every following command answers `no session`.
        # The reply is not the only thing in that file: colabx writes a SyntaxWarning on stderr and
        # both share one redirection, so parsing the whole file as JSON failed on a successful `up`
        # and the recovery reported "no GPU on any account" while holding a live T4. Take the last
        # line that parses.
        SESSION=$(python3 -c '
import json, sys
for line in reversed(open(sys.argv[1], errors="replace").read().splitlines()):
    line = line.strip()
    if not line.startswith("{"):
        continue
    try:
        print(json.loads(line).get("session") or "")
    except json.JSONDecodeError:
        continue
    break
' /tmp/recover-$RUN.up)
        [ -n "$SESSION" ] || { echo "[$(date +%H:%M)] up gave no session name"; tail -3 /tmp/recover-$RUN.up; exit 2; }
        CXFLAGS="-a $acct -s $SESSION"
        echo "[$(date +%H:%M)] runtime up on $gpu as $acct, session $SESSION (round $round)"
        mkdir -p "$HOME/.cache/ocrrag/colab"
        printf '%s' "$acct" >"$HOME/.cache/ocrrag/colab/last-account"
        UP_OK=1
        break 3
      fi
    done
    echo "[$(date +%H:%M)] $acct: $(tail -c 140 /tmp/recover-$RUN.up | tr -d '\n')"
  done
  [ "$round" = 1 ] && {
    echo "[$(date +%H:%M)] no account had a GPU, waiting 300s"
    # Whatever those attempts created is stopped before the second round, so the second round is not
    # blocked by the first round's own leftovers.
    teardown
    sleep 300
  }
done
[ "$UP_OK" = 1 ] || { echo "[$(date +%H:%M)] no GPU on any account"; tail -3 /tmp/recover-$RUN.up; exit 2; }

# The bootstrap is a chain of small steps on purpose. As one long `sh` it hid its own progress: a
# fresh VM with no `.hf_token` failed the first `&&`, the chain fell through to `pip install`, the
# call hung for eleven minutes with no process on the other side, and the recovery looked busy
# while touching nothing. Each step now logs its own line and its own failure.
step() {  # name, seconds, remote command
  local name=$1 limit=$2 cmd=$3 out
  out=$(cx "$limit" sh "$cmd" --timeout "$((limit - 20))" 2>&1 | tail -1)
  if printf '%s' "$out" | grep -q '"ok": true'; then
    echo "[$(date +%H:%M)]   $name ok"
    return 0
  fi
  # An empty answer is not an empty reason: at 12:35 `put` returned nothing at all because the
  # session had already died, and the log said "token on the VM FAILED:" with nothing after it.
  echo "[$(date +%H:%M)]   $name FAILED: ${out:+$(printf '%s' "$out" | tail -c 220)}${out:-the VM answered nothing}"
  return 1
}

# The token lives on disk for the length of one copy and never in the repo.
umask 077; printf '%s' "${HF_TOKEN:?set HF_TOKEN}" > /tmp/hf_token
cx 180 put /tmp/hf_token /content/.hf_token >/dev/null 2>&1; rm -f /tmp/hf_token
step "token on the VM" 200 'test -s /content/.hf_token && chmod 600 /content/.hf_token' || exit 2
labs/colab/pack.sh >/dev/null
cx 300 put /tmp/labs-current.tgz /content/labs-current.tgz >/dev/null 2>&1
step "labs unpacked" 400 'cd /content && tar xzf labs-current.tgz && ls -d labs' || exit 2
# `pip install -qqq` hid the whole story: a fresh VM spent minutes pulling torch and the only
# symptom was "deps missing". Install with output, then ask the VM rather than the exit code.
# torchao is thrown out on purpose. A fresh Colab image ships 0.10.0, and the transformers that trl
# 1.16 pulls refuses to load beside it: "ImportError: Found an incompatible version of torchao.
# Found version 0.10.0, but only versions above 0.16.0 are supported". Nothing here quantizes, so the
# package is dead weight that can only break an import.
DEPLOY='pip install "trl==1.16.0" bitsandbytes 2>&1 | tail -3; pip uninstall -y torchao 2>&1 | tail -1'
# Ask for the import the trainer actually performs, not a cheaper cousin: `import trl, transformers`
# passes while `AutoModelForCausalLM` is where the torchao check blows up.
IMPORTS='python3 -c "import trl, torch, transformers; from transformers import AutoModelForCausalLM; print(1)"'
for attempt in 1 2 3; do
  step "deps install ($attempt/3)" 1400 "$DEPLOY" || true
  step "deps import" 300 "$IMPORTS" && break
  [ "$attempt" = 3 ] && { echo "[$(date +%H:%M)] deps will not install; this is not a night problem"; exit 1; }
done
# The config travels as a file, because `colabx job start` forwards no environment: a recovery
# that relied on exported variables started v3 on a fresh VM while the operator watched v4.
cx 180 put labs/colab/run.env /content/run.env >/tmp/recover-$RUN.put 2>&1 || {
  # This used to say "no labs/colab/run.env" for a failed upload with no session behind it, and the
  # file was on disk the whole time. Say what actually failed.
  echo "[$(date +%H:%M)] run.env upload failed (session ${SESSION:-?}): $(tail -c 200 /tmp/recover-$RUN.put | tr -d '\n')"
  exit 1
}
WANT=$(sed -n 's/^RUN=//p' labs/colab/run.env)
cx 180 job start --name resume labs/colab/resume.py 2>&1 | tail -1
# A recovery that trains the wrong run is worse than a recovery that stops: the GPU is doing
# something plausible and nobody is looking at the right directory.
for _ in $(seq 1 30); do
  GOT=$(cx 90 sh 'grep -a -m1 "^CONFIG run=" /content/.colabx/jobs/resume/out.log' --timeout 60 2>/dev/null \
    | python3 -c 'import json,sys;print(json.load(sys.stdin)["stdout"].strip())' 2>/dev/null)
  [ -n "$GOT" ] && break
  sleep 20
done
case "$GOT" in
  *"run=$WANT "*) echo "[$(date +%H:%M)] config confirmed: $GOT" ;;
  *) echo "[$(date +%H:%M)] WRONG RUN: wanted $WANT, job says '${GOT:-nothing}'"
     cx 120 job kill --name resume >/dev/null 2>&1; exit 1 ;;
esac
