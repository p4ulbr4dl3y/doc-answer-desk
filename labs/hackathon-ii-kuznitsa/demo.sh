#!/usr/bin/env bash
# The jury stand in one command: API with four regulations + seeded tickets, and the web UI.
#
#   bash labs/hackathon-ii-kuznitsa/demo.sh                 # deterministic stub, no GPU
#   bash labs/hackathon-ii-kuznitsa/demo.sh --live URL      # live OpenAI-compatible endpoint
#   bash labs/hackathon-ii-kuznitsa/demo.sh down            # stop what this script started
#
# Defaults: API :8000, web :5173, state /tmp/ocrrag-kuznitsa-demo. The stub answers from the
# same retrieved fragments through the same answerer, so the demo works offline; `--live`
# makes it a real model. Ctrl-C stops both processes.
#
# A fresh state is seeded on every start: four regulations, three tickets, one published
# ruling. `--keep-state` keeps the previous state, e.g. after you published a ruling by hand.
set -uo pipefail

HERE=$(cd "$(dirname "$0")/../.." && pwd)
API_PORT=${API_PORT:-8000}
WEB_PORT=${WEB_PORT:-5173}
STATE_DIR=${STATE_DIR:-/tmp/ocrrag-kuznitsa-demo}
LLM_URL=${LLM_URL:-}
LLM_MODEL=${LLM_MODEL:-gemma-4-E2B-it}
KEEP_STATE=0
MODE=up

while [ $# -gt 0 ]; do
  case "$1" in
    up | down) MODE=$1; shift ;;
    --live) LLM_URL=$2; shift 2 ;;
    --model) LLM_MODEL=$2; shift 2 ;;
    --api-port) API_PORT=$2; shift 2 ;;
    --web-port) WEB_PORT=$2; shift 2 ;;
    --state-dir) STATE_DIR=$2; shift 2 ;;
    --keep-state) KEEP_STATE=1; shift ;;
    -h | --help) sed -n '2,18p' "$0"; exit 0 ;;
    *)
      echo "unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

LOG_DIR=$STATE_DIR/logs

# Each service gets its own session, and the child writes its own pid: `uv run` and `npm`
# both spawn children, so killing the parent pid alone leaves a listener behind.
start_group() {
  local log=$1 pid_file=$2
  shift 2
  setsid bash -c 'echo $$ >"$1"; shift; exec "$@"' _ "$pid_file" "$@" >"$log" 2>&1 &
  for _ in $(seq 1 50); do
    [ -s "$pid_file" ] && return 0
    sleep 0.1
  done
  return 1
}

cleanup() {
  trap - EXIT INT TERM
  for name in api web; do
    pid_file=$STATE_DIR/$name.pid
    if [ -f "$pid_file" ]; then
      pid=$(cat "$pid_file")
      kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null
      rm -f "$pid_file"
    fi
  done
  wait 2>/dev/null
}

if [ "$MODE" = down ]; then
  for name in api web; do
    pid_file=$STATE_DIR/$name.pid
    if [ -f "$pid_file" ]; then
      pid=$(cat "$pid_file")
      kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null
      rm -f "$pid_file"
      echo "stopped $name ($pid)"
    fi
  done
  exit 0
fi

mkdir -p "$LOG_DIR"
if [ "$KEEP_STATE" -eq 0 ]; then
  rm -rf "$STATE_DIR/state"
fi

ask_url="http://127.0.0.1:$API_PORT/v1/healthz"
api_args=(python scripts/demo_stand.py --port "$API_PORT" --state-dir "$STATE_DIR/state")
if [ -n "$LLM_URL" ]; then
  api_args+=(--llm-url "$LLM_URL" --llm-model "$LLM_MODEL")
  wait_for=240
  echo "[demo] live model: $LLM_MODEL at $LLM_URL"
else
  wait_for=60
  echo "[demo] deterministic stub (no GPU); pass --live URL for a real model"
fi

cd "$HERE" || exit 1
start_group "$LOG_DIR/api.log" "$STATE_DIR/api.pid" uv run "${api_args[@]}"

echo "[demo] seeding the corpus on :$API_PORT ..."
for _ in $(seq 1 $((wait_for * 2))); do
  if curl -fsS -m 1 "$ask_url" >/dev/null 2>&1; then
    break
  fi
  if ! kill -0 "$(cat "$STATE_DIR/api.pid")" 2>/dev/null; then
    echo "[demo] API exited during seeding; tail of $LOG_DIR/api.log:" >&2
    tail -20 "$LOG_DIR/api.log" >&2
    exit 1
  fi
  sleep 0.5
done
if ! curl -fsS -m 2 "$ask_url" >/dev/null 2>&1; then
  echo "[demo] API did not become healthy in ${wait_for}s; see $LOG_DIR/api.log" >&2
  exit 1
fi

if [ -d "$HERE/apps/web/node_modules" ]; then
  (
    cd "$HERE/apps/web" || exit 1
    OCRAG_API="http://127.0.0.1:$API_PORT" \
      start_group "$LOG_DIR/web.log" "$STATE_DIR/web.pid" \
      npm run dev -- --host 127.0.0.1 --port "$WEB_PORT"
  )
  for _ in $(seq 1 60); do
    if curl -fsS -m 1 "http://127.0.0.1:$WEB_PORT/" >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
else
  echo "[demo] apps/web/node_modules is missing: run npm ci --prefix apps/web" >&2
fi

docs=$(curl -fsS -m 5 "http://127.0.0.1:$API_PORT/v1/documents?limit=100" |
  python3 -c 'import json,sys; d=json.load(sys.stdin)["documents"]; print(len(d), sum(x["chunks"] for x in d))' 2>/dev/null)
tickets=$(curl -fsS -m 5 "http://127.0.0.1:$API_PORT/v1/quality-tickets" |
  python3 -c 'import json,sys; print(len(json.load(sys.stdin)["items"]))' 2>/dev/null)

cat <<EOF

  API  http://127.0.0.1:$API_PORT   (healthz, /v1/ask)
  Web  http://127.0.0.1:$WEB_PORT   (чат, /quality)
  Data $docs documents, $tickets tickets
  Logs $LOG_DIR

  Сценарий: labs/hackathon-ii-kuznitsa/DEMO.md

  Ctrl-C останавливает стенд; `bash labs/hackathon-ii-kuznitsa/demo.sh down` гасит
  осиротевшие процессы.

EOF

trap cleanup EXIT INT TERM
tail -n 0 -f "$LOG_DIR/api.log" "$LOG_DIR/web.log" 2>/dev/null
