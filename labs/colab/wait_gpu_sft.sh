#!/usr/bin/env bash
# Wait for a Colab T4 and start deep SFT the moment one is assigned.
#
# Colab answers 503 for minutes at a time when the accelerator pool is empty, and the window
# when it does not is unpredictable. Polling by hand spends the window on typing; this loop
# costs nothing and starts the run within three minutes of a card appearing.
set -uo pipefail

cd "$(dirname "$0")/../.." || exit 1

for round in $(seq 1 20); do
    for account in kathryn alt default; do
        answer=$(timeout 420 colabx -a "$account" up --gpu T4 --label deepsft 2>&1 | tail -c 400)
        if printf '%s' "$answer" | grep -q '"ok": *true'; then
            echo "up on $account, round $round, $(date +%H:%M)"
            ACC="$account" RUN=deep-sft bash labs/colab/deep_sft.sh
            started=$?
            # The ping keeps the runtime from being culled for idleness while the job trains.
            # It is tied to this account and dies with this script; a hard 3-hour reclaim is
            # not something a ping can prevent, which is why the hub exists.
            ( for _ in $(seq 1 18); do sleep 600; ACC="$account" bash labs/colab/keepalive.sh; done ) &
            echo "keepalive on $account (pid $!)"
            echo "status: bash labs/colab/deep_status.sh ACC=$account"
            exit "$started"
        fi
        echo "round $round $account: $(printf '%s' "$answer" | head -c 120)"
    done
    sleep 150
done
echo "no gpu after 20 rounds"
exit 1
