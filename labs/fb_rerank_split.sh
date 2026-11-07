#!/usr/bin/env bash
# Keep the rerank splitter alive on firebat.
#
# The splitter is the only thing the deep collection talks to for reranking: it hashes
# the query and picks a host, so a question always gets the same window no matter which
# shard collected it.
#
# The CPU fleet (labs/rr_fleet.sh, ports 8200-8202) is always there. When the Mac GPU is
# free, labs/mac_rerank_tunnel.sh on the Mac opens 8092/8096 on firebat, and setting
# MAC_UPSTREAMS adds them to the rotation:
#
#   MAC_UPSTREAMS="mac-a=http://127.0.0.1:8092=8 mac-b=http://127.0.0.1:8096=8" \
#       bash labs/fb_rerank_split.sh
#
# The weights are the measured capacity shares: one Mac instance does ~8.8 docs/s and
# the whole CPU fleet ~5.8, so the Macs take most of the traffic.
set -uo pipefail

cd "$HOME/ocrrag"
LOG=/tmp/opencode/rerank-split.log
CALLS="$HOME/.cache/ocrrag/deep-trace/rerank-calls.jsonl"

# The fleet script starts two instances by default: a port that is listed here but not
# listening fails a third of the searches, and a failed search is a ruined trace.
FLEET=${FLEET:-"8200 8201"}
MAC_UPSTREAMS=${MAC_UPSTREAMS:-}

# A plain string, not an array: bash 3.2 on this box kills an empty array expansion under
# `set -u`, and the empty case is exactly the one without Mac upstreams.
UPSTREAMS=""
index=0
for port in $FLEET; do
    UPSTREAMS="$UPSTREAMS --upstream cpu-$index=http://127.0.0.1:$port=2"
    index=$((index + 1))
done
for entry in $MAC_UPSTREAMS; do
    UPSTREAMS="$UPSTREAMS --upstream $entry"
done

while true; do
    .venv/bin/python labs/rerank_split.py \
        --listen 8097 \
        --log "$CALLS" \
        $UPSTREAMS \
        >>"$LOG" 2>&1
    sleep 5
done
