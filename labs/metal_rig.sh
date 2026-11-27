#!/usr/bin/env bash
# The local Metal rig: embedder on :8098, reranker on :8090.
#
# Why this file exists. The reranker's flags used to live only in a shell history - `-c 8192`
# was nobody's decision, it was the shape of the command someone typed once. It cost us a
# factor of twenty: a rerank request against 4 fragments took 11.2 s at `-c 8192` and 0.45 s at
# `-c 3072`, and 41 fragments took 11.8 s and 4.6 s. The time was never about the number of
# fragments - 4 and 40 cost the same at 8192 - it was about the context the server allocated,
# which for a bidirectional encoder is pure overhead: llama.cpp builds the attention buffers
# from `-c`, and the reranker needs no KV cache to re-read a passage it will never generate.
#
# Why 3072 and not 2048. Measured token counts with this model's own tokenizer: our longest real
# window is 1377 tokens at `max_hit_chars=3200`, but a pathological window of nothing but
# `1 234 567,89 |` is 2480 - and 47.8% of the corpus is tables. At `-c 2048` such a fragment
# would be truncated silently, which is the exact failure that hid the judge's signal for weeks
# (`per_fragment_chars=700`). 3072 covers 2480 plus the question's 17.
#
# Why `-ub` equals `-c`: one document then fits one compute step. `-ub 2048` with `-c 3072`
# splits every long fragment in two for nothing.
#
# Verified, not assumed: scores at `-c 3072` and at `-c 8192` agree to 1e-3 on all 41 test
# documents, and two runs at the same config agree to 0. The flag changes speed, not numbers.
set -euo pipefail

BIN="${BIN:-$HOME/work/llama.cpp-conv/build-metal/bin/llama-server}"
MODELS="${MODELS:-$HOME/.cache/ocrrag/stack/models}"
EMBED_MODEL="${EMBED_MODEL:-$MODELS/giga-embeddings-480m-0826-q8_0.gguf}"
RERANK_MODEL="${RERANK_MODEL:-$MODELS/edge150m-Q8_0.gguf}"
EMBED_PORT="${EMBED_PORT:-8098}"
RERANK_PORT="${RERANK_PORT:-8200}"

start() {
  local port="$1" name="$2"
  shift 2
  # `lsof -ti :$port` is not the question: it also reports clients and sockets in TIME_WAIT, and
  # it refused to start the reranker while nothing was listening at all. Ask the port whether it
  # serves, and let `bind` be the authority if it does not.
  if curl -sf -m 2 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
    echo "$name: на :$port уже кто-то отвечает, не запускаю" >&2
    return 1
  fi
  "$BIN" "$@" --port "$port" --host 127.0.0.1 &
  local pid=$!
  for _ in $(seq 1 120); do
    if curl -sf -m 1 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
      echo "$name: pid $pid на :$port"
      return 0
    fi
    sleep 1
  done
  echo "$name: не поднялся за 120 с" >&2
  kill -TERM "$pid" 2>/dev/null || true
  return 1
}

case "${1:-up}" in
  up)
    # A 3200-char corpus-v2 table tokenizes to 2151 tokens: at `-ub 2048` llama-server
    # answers 500 "too large to process" instead of embedding it. The embedder must cover
    # the chunker's largest fragment, not the average one.
    start "$EMBED_PORT" embedder -m "$EMBED_MODEL" --embeddings --pooling mean \
      -ngl 99 -c 16384 -b 8192 -ub 8192
    # `-t 8` is this machine's core count and matters only for the CPU-side ops.
    start "$RERANK_PORT" reranker -m "$RERANK_MODEL" --reranking \
      -ngl 99 -c 3072 -b 8192 -ub 3072 -t 8 -tb 8
    ;;
  rerank)
    start "$RERANK_PORT" reranker -m "$RERANK_MODEL" --reranking \
      -ngl 99 -c 3072 -b 8192 -ub 3072 -t 8 -tb 8
    ;;
  embed)
    # A 3200-char corpus-v2 table tokenizes to 2151 tokens: at `-ub 2048` llama-server
    # answers 500 "too large to process" instead of embedding it. The embedder must cover
    # the chunker's largest fragment, not the average one.
    start "$EMBED_PORT" embedder -m "$EMBED_MODEL" --embeddings --pooling mean \
      -ngl 99 -c 16384 -b 8192 -ub 8192
    ;;
  *)
    echo "usage: $0 [up|rerank|embed]" >&2
    exit 2
    ;;
esac
