#!/usr/bin/env bash
# Canonical rerankers on the Mac, reachable from firebat over a reverse SSH tunnel.
#
# Why the Mac owns the reranker during deep-trace collection:
# - the reranker is the bottleneck of a search: 40 candidates, 8 docs per request;
# - measured on the same GGUF: 2.9 docs/s on the firebat CPU, 8.8 docs/s on one
#   Mac (Metal) instance, 17.8 docs/s on two Mac instances, 7.1 docs/s on two
#   firebat instances. One Mac instance saturates its GPU at ~9 docs/s, so two
#   instances are the way to use the Metal card.
#
# The GGUF is the one firebat uses (sha256 e401e848...), copied here so both hosts
# score with the same weights. The llama.cpp builds differ (Mac Metal, firebat
# CPU), so scores differ by ~0.01 and near-ties can swap by one chunk: the
# splitter (labs/rerank_split.py) routes a query by its hash, so a question is
# always reranked by the same host and its window does not depend on the shard.
#
# Ports on the Mac: 8091 and 8093 are the two reranker instances.
# Ports on firebat: 8092 and 8096 are the tunnel endpoints to them.
set -euo pipefail

MODELS="${MODELS:-$HOME/.cache/ocrrag/stack/models}"
GGUF="$MODELS/edge150m-Q8_0.gguf"
SERVER="${LLAMA_SERVER:-/Users/yegor/work/llama.cpp-conv/build-m/bin/llama-server}"
SSH_HOST="${SSH_HOST:-firebat-ip}"
LOG_DIR="${LOG_DIR:-/tmp/opencode}"
TUNNEL_LOG="$LOG_DIR/rerank-tunnel.log"

mkdir -p "$LOG_DIR"

if [ ! -f "$GGUF" ]; then
  echo "missing $GGUF" >&2
  exit 1
fi

# `-np` is the number of sequences the GPU can run at once, and a rerank request carries
# 8 documents: with `-np 2` the batch is four rounds of two, which caps one instance at
# ~2 docs/s no matter how idle the GPU looks. `-c` is the context of *all* slots together,
# so it has to be `per-slot * slots`, and a slot needs ~8k for the longest chunk.
SLOTS="${SLOTS:-8}"
SLOT_CTX="${SLOT_CTX:-8192}"
start_reranker() {
  local port="$1"
  if curl -sf -m 3 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
    return
  fi
  echo "starting reranker on :$port (slots=$SLOTS ctx=$((SLOT_CTX * SLOTS)))"
  "$SERVER" -m "$GGUF" --rerank --pooling rank -ngl 99 \
    -c $((SLOT_CTX * SLOTS)) -b 8192 -ub 3072 \
    -t 8 -tb 8 -np "$SLOTS" --port "$port" --host 127.0.0.1 >>"$LOG_DIR/rerank$port.log" 2>&1 &
  for _ in $(seq 1 30); do
    curl -sf -m 2 "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break
    sleep 1
  done
}

start_reranker 8091
start_reranker 8093

echo "starting tunnel $SSH_HOST: 8092->8091, 8096->8093"
while true; do
  ssh -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -R 8092:127.0.0.1:8091 -R 8096:127.0.0.1:8093 "$SSH_HOST" -N >>"$TUNNEL_LOG" 2>&1 || true
  sleep 5
done
