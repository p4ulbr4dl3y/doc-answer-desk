#!/usr/bin/env bash
# Start the deep-trace collection in shards.
#
# One trace file per shard: the plugin appends to a single path, and two collectors writing
# one file would interleave halves of a record. Each shard gets its own spec, its own
# session id and its own slice of the rows.
#
#   SHARDS=12 STEP=70 bash labs/deep_shards.sh
#
# `--offset/--limit` slice the whole row list, not the pending one: a shard that restarts
# owns exactly the same rows it owned before. `--done-from` makes the shards share what is
# already finished, so a slice that shifted under an older run is never collected twice.
set -euo pipefail

cd "$(dirname "$0")/.."

SHARDS=${SHARDS:-6}
STEP=${STEP:-140}
EFFORT=${EFFORT:-low}
TAG=${TAG:-}
ROWS=${ROWS:-$HOME/.cache/ocrrag/deep-trace/deep-rows.jsonl}
SPLITS=${SPLITS:-train,val}
STATE=${STATE:-$HOME/.cache/ocrrag/deep-trace}
PY=.venv/bin/python

# The tag keeps two efforts apart: the A/B runs the same slice twice, and the two
# efforts must not write into the same trace file. The done-set is scoped by tag for
# the same reason - medium must collect the questions low already has.
for index in $(seq 0 $((SHARDS - 1))); do
    spec="$STATE/spec-${TAG}s${index}.yaml"
    trace="$STATE/deep-only-${TAG}s${index}.jsonl"
    summary="$STATE/deep-summary-${TAG}s${index}.jsonl"
    log="$STATE/shard-${TAG}${index}.log"
    session="ses_$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
    "$PY" labs/deep_traces.py render \
        --out "$spec" --trace "$trace" --session "$session" --effort "$EFFORT" >/dev/null
    setsid nohup "$PY" labs/deep_traces.py deep-only \
        --spec "$spec" \
        --summary "$summary" \
        --provenance "$STATE/provenance-${TAG}s${index}.json" \
        --rows "$ROWS" \
        --splits "$SPLITS" \
        --shard "$index" \
        --offset $((index * STEP)) \
        --limit "$STEP" \
        --done-from "$STATE/deep-only-${TAG}s[0-9]*.jsonl" \
        --done-from "$STATE/deep-summary-${TAG}s[0-9]*.jsonl" \
        </dev/null >"$log" 2>&1 &
    echo "shard $index: pid $!, rows $((index * STEP))-$((index * STEP + STEP - 1)), log $log"
done
