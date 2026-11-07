#!/usr/bin/env bash
# Put the firebat stand back up, in the order that matters, and prove each layer.
#
# Why a script and not four remembered commands: the box went down on 5 Nov with the store,
# the embedder, the rerank fleet and the splitter at once, and every attempt at the sequence
# ended differently. The layer that punishes guessing is the env server: it builds the whole
# pipeline at start, and a dead upstream does not make it fail - it hangs in a socket, which
# is how a collection sat at zero rows for twenty minutes with every process alive.
#
#   bash labs/fb_stand.sh           # bring up what is down, report every layer
#   bash labs/fb_stand.sh --check   # report only, start nothing
#
# Exit 0 only if all five layers answer. The reranker fleet is two instances because the
# splitter lists them both: a port listed but not listening fails a third of the searches.
set -uo pipefail
cd "$HOME/ocrrag" || exit 1

CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

TOKEN_FILE=${TOKEN_FILE:-$HOME/.cache/ocrrag/deep-trace/env.token}
SPEC=${SPEC:-$HOME/.cache/ocrrag/deep-trace/spec-s0.yaml}
EMBED=${EMBED:-$HOME/models/gguf/giga-embeddings-480m-0826-q8_0.gguf}
FLEET=${FLEET:-"8200 8201"}
LOG_DIR=${LOG_DIR:-/tmp/opencode}

export PATH="$PATH:/usr/local/bin:/usr/bin"
mkdir -p "$LOG_DIR"

code() { curl -s -m 5 -o /dev/null -w "%{http_code}" "$@" 2>/dev/null; }
wait_for() { # url, tries, extra curl args
    local url=$1 tries=$2
    shift 2
    for _ in $(seq 1 "$tries"); do
        [ "$(code "$@" "$url")" = "200" ] && return 0
        sleep 2
    done
    return 1
}

report() { # name, state
    printf '%-12s %s\n' "$1" "$2"
}

STATUS=0

# 1. store. The container holds the corpus index; without it a search returns nothing and
# every stratum label in an eval is a lie.
pg_up() { docker exec ocrrag-pgvector pg_isready -U ocrrag >/dev/null 2>&1; }
if ! pg_up && [ "$CHECK_ONLY" = 0 ]; then
    docker start ocrrag-pgvector >/dev/null 2>&1
    for _ in $(seq 1 20); do pg_up && break; sleep 1; done
fi
if pg_up; then
    report store "up ($(docker exec ocrrag-pgvector psql -U ocrrag -d ocrrag -tAc \
        'select count(*) from eval_chunks' 2>/dev/null | tr -d ' ') chunks)"
else
    report store "DOWN"; STATUS=1
fi

# 2. embedder. Query embedding is 30-40 ms here and the index on the box was built with these
# vectors - a reranker on another host is fine, another embedder is not.
if [ "$(code http://127.0.0.1:8098/health)" != "200" ] && [ "$CHECK_ONLY" = 0 ]; then
    nohup llama-server -m "$EMBED" --embeddings --pooling mean \
        -c 8192 -np 1 -b 8192 -ub 8192 -t 6 -ngl 0 \
        --port 8098 --host 127.0.0.1 >>"$LOG_DIR/embed.log" 2>&1 &
fi
if wait_for http://127.0.0.1:8098/health 45; then
    report embedder up
else
    report embedder DOWN; STATUS=1
fi

# 3. reranker fleet. Two instances, two slots each: 10 docs/s together against 2.9 for one.
need_fleet=0
for port in $FLEET; do
    [ "$(code "http://127.0.0.1:$port/health")" = "200" ] || need_fleet=1
done
if [ "$need_fleet" = 1 ] && [ "$CHECK_ONLY" = 0 ]; then
    INSTANCE_PORTS="$FLEET" bash labs/rr_fleet.sh >>"$LOG_DIR/fleet-up.log" 2>&1
fi
fleet_ok=1
for port in $FLEET; do
    wait_for "http://127.0.0.1:$port/health" 60 || fleet_ok=0
done
if [ "$fleet_ok" = 1 ]; then
    report rerank "up ($FLEET)"
else
    report rerank DOWN; STATUS=1
fi

# 4. splitter. It hashes the query, so one question always gets the same window; the deep
# collection talks to nothing else.
if [ "$(code http://127.0.0.1:8097/health)" != "200" ] && [ "$CHECK_ONLY" = 0 ]; then
    FLEET="$FLEET" nohup bash labs/fb_rerank_split.sh >>"$LOG_DIR/split-up.log" 2>&1 &
fi
if wait_for http://127.0.0.1:8097/health 45; then
    report splitter up
else
    report splitter DOWN; STATUS=1
fi

# 5. env server. Last and only after the layers it calls answer: a search through a dead
# upstream does not return an error, it blocks, and the caller reads that as a slow model.
if [ ! -f "$TOKEN_FILE" ]; then
    report env "no token at $TOKEN_FILE"; STATUS=1
else
    token=$(cat "$TOKEN_FILE")
    if [ "$(code -H "Authorization: Bearer $token" http://127.0.0.1:9101/health)" != "200" ] &&
        [ "$CHECK_ONLY" = 0 ]; then
        nohup .venv/bin/python labs/deep_env_server.py --spec "$SPEC" --token "$token" \
            --port 9101 >>"$LOG_DIR/env-server.log" 2>&1 &
    fi
    if wait_for http://127.0.0.1:9101/health 90 -H "Authorization: Bearer $token"; then
        report env "up (spec $(basename "$SPEC"))"
    else
        report env DOWN; STATUS=1
    fi
fi

exit $STATUS
