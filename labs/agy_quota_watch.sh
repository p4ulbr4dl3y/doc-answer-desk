#!/bin/bash
# Watch the teacher's subscription, not the teacher's process.
#
# The five-hour window is metered and the failure is quiet: calls start returning ERROR, the shim
# turns them into 502, and the builder spends a chunk row on a question it will ask again. No
# watchdog can fix that - the fix is another account or a five-hour wait - so this one exists to
# wake a human and says so through its exit code: 0 healthy, 1 look at the subscription.
#
# That contract was broken by the caller, not by this script: the loop was launched as
# `while :; do bash agy_quota_watch.sh || exit 1; sleep 300; done | tail -40`, and a pipeline
# reports the exit status of `tail`. The alarm for a banned account fired and reached nobody.
# Launch it without a pipe: the job runner already keeps the log.
set -u
cd "$(dirname "$0")/.." || exit 1
WINDOW_MIN=${WINDOW_MIN:-10}
LIMIT=${LIMIT:-4}

out=$(uv run python labs/agy_quota.py --minutes "$WINDOW_MIN" 2>&1) || { echo "quota check failed: $out"; exit 0; }
banned=$(sed -n 's/^banned=//p' <<<"$out")
out=$(grep -v '^banned=' <<<"$out")
read -r calls bad reasons <<<"$out"
echo "$(date +%H:%M:%S) last ${WINDOW_MIN}m: ${calls} calls, ${bad} not SUCCESS (${reasons})"
if [[ $reasons == *quota* || $reasons == *429* || $reasons == *limit* || $reasons == *credits* ]]; then
    echo "QUOTA: the subscription is refusing - switch the account or wait for the window"
    exit 1
fi
if [ -n "${banned:-}" ]; then
    echo "BANNED: ${banned} teacher calls in ${WINDOW_MIN}m are a disabled account (403, ToS)."
    echo "A wait does not fix this: another account or an appeal does. Teacher is down."
    exit 1
fi
if ((bad >= LIMIT)); then
    echo "SUSPECT: ${bad} failed teacher calls in ${WINDOW_MIN}m without a quota word"
    exit 1
fi
exit 0
