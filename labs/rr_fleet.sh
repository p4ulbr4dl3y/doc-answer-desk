#!/usr/bin/env bash
# The reranker fleet on firebat, CPU only.
#
# The Mac GPU is busy, so the whole rerank load lives here. Three instances, two slots
# each, four threads: 10 docs/s measured against 2.9 for a single instance and 6.4 for
# five instances of one slot. The context is the detail that matters: a request of eight
# documents is ~5000 tokens, so a slot needs 8192 of its own - with `-c 3072` the server
# silently splits the work into several passes and the instance looks busy while doing
# a third of the work.
#
# The splitter (labs/rerank_split.py) fronts these and hashes the query, so a question
# always gets the same window whichever instance scored it.
set -uo pipefail

GGUF=${GGUF:-/home/yegor/rrk-lab/edge150m-Q8_0.gguf}
INSTANCE_PORTS=${INSTANCE_PORTS:-"8200 8201 8202"}
SLOTS=${SLOTS:-2}
THREADS=${THREADS:-4}
LOG=${LOG:-/tmp/opencode/rerank-fleet.log}

pkill -f "edge150m-Q8_0.gguf" || true
sleep 2

for port in $INSTANCE_PORTS; do
    nohup llama-server -m "$GGUF" --rerank --pooling rank -ngl 99 \
        -c $((8192 * SLOTS)) -b 8192 -ub 3072 -t "$THREADS" -tb "$THREADS" \
        -np "$SLOTS" --port "$port" --host 127.0.0.1 \
        >>"$LOG" 2>&1 &
    echo "reranker on :$port (slots=$SLOTS threads=$THREADS)"
done

for port in $INSTANCE_PORTS; do
    for _ in $(seq 1 30); do
        curl -sf -m 2 "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break
        sleep 1
    done
    curl -sf -m 3 "http://127.0.0.1:$port/health" >/dev/null && echo "  :$port up" || echo "  :$port DOWN"
done
