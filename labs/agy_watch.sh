#!/usr/bin/env bash
# Keep the agy shim alive and say where the run is, every ten minutes.
#
# The shim is the only path from the builder to the teacher: if it dies mid-run every call in
# flight fails, the builder retries once and writes an error row. A restart costs a couple of
# 502s; not restarting costs the rest of the night.
set -uo pipefail

cd "$(dirname "$0")/.." || exit 1
INTERVAL=${INTERVAL:-600}
# One watcher per account: two shims on two VPS, same script, different port and host.
PORT=${PORT:-8110}
HOST=${HOST:-f1}
LOG=${LOG:-/tmp/shim-$PORT.log}

unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

while true; do
  if ! lsof -ti tcp:"$PORT" >/dev/null 2>&1; then
    {
      echo "[watch $(date +%H:%M:%S)] shim is down, restarting"
      nohup uv run python labs/agy_shim.py --host "$HOST" --port "$PORT" --effort medium \
        >>"$LOG" 2>&1 &
    } || echo "[watch] restart failed"
    sleep 20
  fi

  run=$(ls -dt ~/.cache/ocrrag/sft/runs/*/ 2>/dev/null | head -1)
  if [ -n "$run" ]; then
    records=$(wc -l <"$run/records.jsonl" 2>/dev/null || echo 0)
    windows=$(wc -l <"$run/windows.jsonl" 2>/dev/null || echo 0)
    errors=$(wc -l <"$run/errors.jsonl" 2>/dev/null || echo 0)
    calls=$(wc -l <~/.cache/ocrrag/agy/shim.jsonl 2>/dev/null || echo 0)
    echo "[watch $HOST:$PORT $(date +%H:%M:%S)] $(basename "$run") records=$records windows=$windows errors=$errors agy_calls=$calls"
  fi
  sleep "$INTERVAL"
done
