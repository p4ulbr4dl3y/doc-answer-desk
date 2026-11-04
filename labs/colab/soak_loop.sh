#!/bin/bash
# Build dataset rows only while the provider is answering.
#
# On 2026-11-04 a6api went from 200-in-1s to 200-in-55s to 502-in-nothing. The soak kept firing
# requests into that wall: six concurrent calls x three retries each, 79 failed chunks in 25 minutes,
# and two finished chunks. The provider was the constraint, so asking it harder was the one thing
# that could not help. This loop asks once, cheaply, before spending a pass.
#
# A probe timeout is not a verdict on the provider: it is a verdict on this minute. So the loop
# sleeps and asks again, and it never exits because of a bad probe - only because there is nothing
# left to build or because someone stopped it.
#
#   ANSWERER_API_KEY=... labs/colab/soak_loop.sh        # ~30 min pass, 5 min backoff
#
# Env: RUN_MIN_CHARS (1000), RUN_MAX_CHARS (3200), RUN_PLAIN (300), RUN_TABLE (300),
#      RUN_CONCURRENCY (4), PASS_TIMEOUT (2400), BACKOFF (300), PROBE_MAX_TIME (25),
#      RUN_SHARD (empty = the whole pool, or `i/n` = one slice of it)
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
MIN_CHARS=${RUN_MIN_CHARS:-1000}
MAX_CHARS=${RUN_MAX_CHARS:-3200}
PLAIN=${RUN_PLAIN:-300}
TABLE=${RUN_TABLE:-300}
CONCURRENCY=${RUN_CONCURRENCY:-4}
# Two loops on the same pool pay twice for the chunks they both have in flight: `--resume` skips
# what is *finished*, not what is being asked right now. A shard partition is the only safe way to
# parallelise, and it is decided by chunk id before any work starts.
SHARD_ARG=""
if [ -n "${RUN_SHARD:-}" ]; then
  SHARD_ARG="--shard $RUN_SHARD"
  echo "=== shard ${RUN_SHARD}: this loop owns only its slice of the pool"
fi
PASS_TIMEOUT=${PASS_TIMEOUT:-2400}
BACKOFF=${BACKOFF:-300}
PROBE_MAX_TIME=${PROBE_MAX_TIME:-25}
URL=${ANSWERER_BASE_URL:-https://api.a6api.vip/v1}
LOG=${SOAK_LOG:-$HOME/.cache/ocrrag/sft/soak-600.log}
mkdir -p "$(dirname "$LOG")"

probe() {  # 0 = the provider answered a real completion in time, 1 = it did not
  local code
  code=$(timeout $((PROBE_MAX_TIME + 10)) curl -s -o /dev/null -w '%{http_code}' --max-time "$PROBE_MAX_TIME" \
    -X POST "$URL/chat/completions" \
    -H "Authorization: Bearer ${ANSWERER_API_KEY:?set ANSWERER_API_KEY}" \
    -H 'Content-Type: application/json' \
    -d '{"model":"'"${ANSWERER_MODEL:-deepseek-v4.1-flash}"'","messages":[{"role":"user","content":"ок"}],"max_tokens":3}' \
    2>/dev/null)
  [ "$code" = 200 ]
}

for _ in $(seq 1 240); do
  if ! probe; then
    echo "[$(date +%H:%M)] provider is not answering within ${PROBE_MAX_TIME}s; sleeping ${BACKOFF}s"
    sleep "$BACKOFF"
    continue
  fi
  echo "=== pass at $(date +%H:%M:%S), chars ${MIN_CHARS}-${MAX_CHARS}, concurrency ${CONCURRENCY}"
  timeout "$PASS_TIMEOUT" uv run python -u labs/sft_build.py \
    --plain "$PLAIN" --table "$TABLE" --per-document 40 \
    --min-chars "$MIN_CHARS" --max-chars "$MAX_CHARS" \
    --negatives-share 1.0 --concurrency "$CONCURRENCY" --resume latest $SHARD_ARG \
    > "$LOG" 2>&1
  rc=$?
  rg -v '^\s*$' "$LOG" | tail -6
  echo "=== rc=$rc at $(date +%H:%M:%S)"
  # An empty plan is the only honest reason to stop: the window has nothing left to pay for.
  if rg -q 'no chunks' "$LOG"; then
    echo "[$(date +%H:%M)] candidates exhausted; the loop is done"
    exit 0
  fi
  sleep 20
done
echo "[$(date +%H:%M)] out of passes"
