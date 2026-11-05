#!/usr/bin/env bash
# One command that owns the deep SFT run across Colab's three-hour sessions.
#
#   bash labs/colab/deep_loop.sh &                 # 8 hours of supervision
#   CYCLES=96 SLEEP=300 bash labs/colab/deep_loop.sh
#
# Each cycle answers one question: is the trainer process alive on the account that has the GPU?
# If yes, ping the runtime (Colab culls idle sessions) and sleep. If no - a reclaim, a crash, a
# probe that found no window - start again: `deep_sft.sh` uploads the code and the dataset, and
# the trainer resumes from the last hub checkpoint, so a lost session costs minutes.
#
# It never starts a second trainer: `deep_sft.sh` refuses when the card is busy, and this loop
# treats "busy" as "someone is training", not as a failure to retry in a tight loop.
set -uo pipefail

CYCLES=${CYCLES:-48}
SLEEP=${SLEEP:-600}
RUN=${RUN:-deep-sft}
ACC=${ACC:-oliver}
ACCOUNTS=${ACCOUNTS:-"$ACC kathryn alt default"}
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

alive() {
    local answer
    # `pgrep -f "lfm3_sft.py"` matches the shell that runs pgrep itself, because the pattern is
    # part of that shell's command line: the loop read "running" while the card was idle. The
    # bracket makes the pattern absent from the command line that carries it.
    answer=$(timeout 150 colabx -a "$1" sh 'pgrep -f "lfm3_sft[.]py" >/dev/null && echo trainer' \
        --timeout 130 2>/dev/null)
    printf '%s' "$answer" | grep -q '"trainer"'
}

for cycle in $(seq 1 "$CYCLES"); do
    if alive "$ACC"; then
        echo "[$(date +%H:%M)] cycle $cycle: running on $ACC"
        ACC="$ACC" bash labs/colab/keepalive.sh
        sleep "$SLEEP"
        continue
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
