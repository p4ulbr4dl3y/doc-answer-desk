#!/usr/bin/env bash
# The MLX stand: the same three ports the GGUF rig uses, served by Metal.
#
#   bash labs/mlx_rig.sh up      # start what is down, wait for every /health
#   bash labs/mlx_rig.sh ocr     # only the OCR-VLM on :8099 (production needs just this)
#   bash labs/mlx_rig.sh check   # report only, start nothing
#   bash labs/mlx_rig.sh down    # stop the three processes this script started
#
# The ports are the spec's (configs/pipeline/mac-mlx.yaml): 8098 embedder, 8090 reranker,
# 8081 answerer, 8099 ocr. The embedder, the reranker and the OCR server are llama.cpp
# shapes that MLX does not ship, so they come from labs/mlx_servers.py; the answerer is
# a text model, so it is served by mlx_lm.server (mlx_vlm.server loads VLMs only).
#
# Nothing here is production and the interpreter is not in the repo: the MLX venv and the
# converted model directories live outside it, so every path is an environment variable
# with the value this Mac happens to have.
set -uo pipefail

HERE=$(cd "$(dirname "$0")/.." && pwd)
MLX_PY=${MLX_PY:-/Users/yegor/.local/share/ocrrag-mlx/bin/python}
MLX_MODELS=${MLX_MODELS:-/Users/yegor/.cache/ocrrag/mlx}
EMBED_MODEL=${EMBED_MODEL:-$MLX_MODELS/giga-embeddings-480m-mlx-q8}
RERANK_MODEL=${RERANK_MODEL:-$MLX_MODELS/ru-reranker-edge-150m-mlx}
CHAT_MODEL=${CHAT_MODEL:-$MLX_MODELS/Qwen3-1.7B-MLX-8bit}
OCR_MODEL=${OCR_MODEL:-mlx-community/Unlimited-OCR-2-4bit}
EMBED_PORT=${EMBED_PORT:-8098}
RERANK_PORT=${RERANK_PORT:-8090}
CHAT_PORT=${CHAT_PORT:-8081}
OCR_PORT=${OCR_PORT:-8099}
LOG_DIR=${LOG_DIR:-$MLX_MODELS/logs}
RUN_DIR=${RUN_DIR:-$MLX_MODELS/run}
# The chunker's token counter: `tokenizer_path` in configs/pipeline/mac-mlx.yaml points here,
# and a missing file is a refused start, not a fallback to a char ratio.
GIGA_TOKENIZER=${GIGA_TOKENIZER:-/Users/yegor/models/gguf/tokenizer-giga.json}

mkdir -p "$LOG_DIR" "$RUN_DIR"
PATH="$PATH:/opt/homebrew/bin"

mode=${1:-check}

code() { curl -s -m 5 -o /dev/null -w "%{http_code}" "$@" 2>/dev/null; }

wait_for() { # name, url, tries
    local name=$1 url=$2 tries=$3
    for _ in $(seq 1 "$tries"); do
        [ "$(code "$url")" = "200" ] && return 0
        sleep 2
    done
    echo "$name never answered $url; log: $LOG_DIR/$name.log" >&2
    return 1
}

start() { # name, port, command...
    local name=$1 port=$2
    shift 2
    if [ "$(code "http://127.0.0.1:$port/health")" = "200" ]; then
        echo "$name already up on :$port"
        return 0
    fi
    ( cd "$HERE" && nohup "$@" >"$LOG_DIR/$name.log" 2>&1 & echo $! >"$RUN_DIR/$name.pid" )
    wait_for "$name" "http://127.0.0.1:$port/health" 90
}

stop() { # name, port
    local name=$1 port=${2:-} pid live_pid
    pid=$(cat "$RUN_DIR/$name.pid" 2>/dev/null) || true
    if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then
        # The servers spawn no children of their own; one signal is enough for the group.
        pkill -TERM -P "$pid" 2>/dev/null
        kill -TERM "$pid" 2>/dev/null
        echo "$name stopped (pid $pid)"
    elif [ -n "$port" ] && [ "$(code "http://127.0.0.1:$port/health")" = "200" ]; then
        live_pid=$(lsof -ti :"$port" 2>/dev/null | head -n 1)
        if [ -n "$live_pid" ]; then
            kill -TERM "$live_pid" 2>/dev/null
            echo "$name stopped on :$port (pid $live_pid)"
        else
            echo "$name not running"
        fi
    else
        echo "$name not running"
    fi
    rm -f "$RUN_DIR/$name.pid"
}

# Paths the spec names by path: a missing one is a refused start (the chunker raises
# `PermanentError` on a missing tokenizer), so `up` reports it before loading any weights
# instead of leaving three servers running against a spec that cannot ingest.
preflight() {
    local status=0 artifact
    for artifact in "$GIGA_TOKENIZER" "$EMBED_MODEL" "$RERANK_MODEL" "$CHAT_MODEL"; do
        if [ ! -e "$artifact" ]; then
            printf 'missing artifact: %s\n' "$artifact" >&2
            status=1
        fi
    done
    return $status
}

up() {
    local status=0
    preflight || return 1
    start embed "$EMBED_PORT" "$MLX_PY" labs/mlx_servers.py embed \
        --model "$EMBED_MODEL" --port "$EMBED_PORT" || status=1
    start rerank "$RERANK_PORT" "$MLX_PY" labs/mlx_servers.py rerank \
        --model "$RERANK_MODEL" --port "$RERANK_PORT" || status=1
    if [[ "$CHAT_MODEL" == *.gguf ]]; then
        start answerer "$CHAT_PORT" llama-server \
            -m "$CHAT_MODEL" --host 127.0.0.1 --port "$CHAT_PORT" \
            -c 24576 -np 1 -b 2048 -ub 512 -ngl 99 -fa on --reasoning on \
            --alias "Qwen3-1.7B" || status=1
    else
        # An MLX directory: text model -> mlx_lm.server. The spec carries the sampling
        # parameters (Qwen3 non-thinking recommendations) in `extra_body`, and this server
        # reads top_p/top_k/min_p/presence_penalty from the request body.
        start answerer "$CHAT_PORT" "$MLX_PY" -m mlx_lm.server \
            --model "$CHAT_MODEL" --host 127.0.0.1 --port "$CHAT_PORT" || status=1
    fi
    start ocr "$OCR_PORT" "$MLX_PY" labs/mlx_servers.py ocr \
        --model "$OCR_MODEL" --port "$OCR_PORT" || status=1
    return $status
}

check() {
    local status=0 layer
    for layer in "embed $EMBED_PORT" "rerank $RERANK_PORT" "answerer $CHAT_PORT" "ocr $OCR_PORT"; do
        # shellcheck disable=SC2086  # the pair is a name and a port, split on purpose
        set -- $layer
        if [ "$(code "http://127.0.0.1:$2/health")" = "200" ]; then
            printf '%-9s up   :%s\n' "$1" "$2"
        else
            printf '%-9s DOWN :%s\n' "$1" "$2"
            status=1
        fi
    done
    printf '%-9s %s\n' models "$(code "http://127.0.0.1:$CHAT_PORT/v1/models")"
    # Artifacts the spec names by path: the stand refuses to start without them, so `check`
    # reports them next to the ports instead of letting `up` fail on the first ingest.
    for artifact in "$GIGA_TOKENIZER" "$EMBED_MODEL" "$RERANK_MODEL" "$CHAT_MODEL"; do
        if [ -e "$artifact" ]; then
            printf '%-9s ok   %s\n' artifact "$artifact"
        else
            printf '%-9s MISSING %s\n' artifact "$artifact"
            status=1
        fi
    done
    return $status
}

case "$mode" in
    up) up ;;
    ocr) start ocr "$OCR_PORT" "$MLX_PY" labs/mlx_servers.py ocr \
            --model "$OCR_MODEL" --port "$OCR_PORT" ;;
    down) stop ocr "$OCR_PORT"; stop answerer "$CHAT_PORT"; stop rerank "$RERANK_PORT"; stop embed "$EMBED_PORT" ;;
    check) check ;;
    *) echo "usage: $0 {up|ocr|down|check}" >&2; exit 2 ;;
esac
