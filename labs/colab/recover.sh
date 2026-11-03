#!/bin/bash
# Rebuild a reclaimed Colab session and continue the run from the last hub checkpoint.
#
# Two failures shaped this script:
#   * `failed to create session` looks identical for "the free T4 pool is full" and "this account's
#     accelerator quota is spent for the day". Retrying one account forever burns hours - so after
#     one pass over the accelerators, switch accounts. Each account has its own quota and token.
#   * `pkill` on this script killed the watchdog's child instead of the stuck run; do not kill it
#     from the outside, let watch.sh call it and judge the exit code.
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

colabx down --all >/dev/null 2>&1   # a dead runtime stays registered as live and blocks --new
UP_OK=0
ACCOUNTS="$(colabx account ls 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(" ".join(a["account"] for a in d["accounts"]))')"
echo "[$(date +%H:%M)] accounts: $ACCOUNTS"
for round in 1 2; do
  for acct in $ACCOUNTS; do
    colabx account use "$acct" >/dev/null 2>&1 || continue
    for gpu in T4 L4 G4; do
      if colabx up --gpu "$gpu" --label lfm3 --new >/tmp/recover-$RUN.up 2>&1; then
        # `--new` names the session itself, so a name carried in from an earlier recovery points at
        # the dead runtime and every following command answers `no session`. Take the name out of
        # the reply and make it current, instead of assuming the label is the identity.
        SESSION=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["session"])' \
          /tmp/recover-$RUN.up 2>/dev/null)
        [ -n "$SESSION" ] || { echo "[$(date +%H:%M)] up gave no session name"; tail -3 /tmp/recover-$RUN.up; exit 1; }
        colabx use "$SESSION" >/dev/null 2>&1
        echo "[$(date +%H:%M)] runtime up on $gpu as $acct, session $SESSION (round $round)"
        UP_OK=1
        break 3
      fi
    done
    echo "[$(date +%H:%M)] $acct: $(tail -c 140 /tmp/recover-$RUN.up | tr -d '\n')"
  done
  [ "$round" = 1 ] && { echo "[$(date +%H:%M)] no account had a GPU, waiting 300s"; sleep 300; }
done
[ "$UP_OK" = 1 ] || { echo "[$(date +%H:%M)] no GPU on any account"; tail -3 /tmp/recover-$RUN.up; exit 1; }

# The token lives on disk for the length of one copy and never in the repo.
umask 077; printf '%s' "${HF_TOKEN:?set HF_TOKEN}" > /tmp/hf_token
colabx put /tmp/hf_token /content/.hf_token >/dev/null 2>&1; rm -f /tmp/hf_token
labs/colab/pack.sh >/dev/null
colabx put /tmp/labs-current.tgz /content/labs-current.tgz >/dev/null 2>&1
colabx sh 'cd /content && chmod 600 .hf_token && tar xzf labs-current.tgz && pip uninstall -y -qqq torchao 2>/dev/null; pip install -qqq "trl==1.16.0" bitsandbytes 2>&1 | tail -1' --timeout 900 >/dev/null 2>&1
# The config travels as a file, because `colabx job start` forwards no environment: a recovery
# that relied on exported variables started v3 on a fresh VM while the operator watched v4.
colabx put labs/colab/run.env /content/run.env >/tmp/recover-$RUN.put 2>&1 || {
  # This used to say "no labs/colab/run.env" for a failed upload with no session behind it, and the
  # file was on disk the whole time. Say what actually failed.
  echo "[$(date +%H:%M)] run.env upload failed (session ${SESSION:-?}): $(tail -c 200 /tmp/recover-$RUN.put | tr -d '\n')"
  exit 1
}
WANT=$(sed -n 's/^RUN=//p' labs/colab/run.env)
colabx job start --name resume labs/colab/resume.py 2>&1 | tail -1
# A recovery that trains the wrong run is worse than a recovery that stops: the GPU is doing
# something plausible and nobody is looking at the right directory.
for _ in $(seq 1 30); do
  GOT=$(colabx sh 'grep -a -m1 "^CONFIG run=" /content/.colabx/jobs/resume/out.log' --timeout 60 2>/dev/null \
    | python3 -c 'import json,sys;print(json.load(sys.stdin)["stdout"].strip())' 2>/dev/null)
  [ -n "$GOT" ] && break
  sleep 20
done
case "$GOT" in
  *"run=$WANT "*) echo "[$(date +%H:%M)] config confirmed: $GOT" ;;
  *) echo "[$(date +%H:%M)] WRONG RUN: wanted $WANT, job says '${GOT:-nothing}'"
     colabx job kill --name resume >/dev/null 2>&1; exit 1 ;;
esac
