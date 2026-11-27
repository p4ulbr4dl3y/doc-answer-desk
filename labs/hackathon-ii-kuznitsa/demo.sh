#!/usr/bin/env bash
# The jury stand in one command: API with four regulations + seeded tickets, and the web UI.
#
#   bash labs/hackathon-ii-kuznitsa/demo.sh                 # deterministic stub, no GPU
#   bash labs/hackathon-ii-kuznitsa/demo.sh --live URL      # live OpenAI-compatible endpoint
#   bash labs/hackathon-ii-kuznitsa/demo.sh down            # stop what this script started
#   bash labs/hackathon-ii-kuznitsa/demo.sh --host 0.0.0.0  # reachable from the local network
#
# Defaults: API :8000, web :5173, bind 127.0.0.1, state /tmp/ocrrag-kuznitsa-demo. The stub answers from the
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
HOST=${HOST:-127.0.0.1}
LLM_URL=${LLM_URL:-}
LLM_MODEL=${LLM_MODEL:-gemma-4-E2B-it}
KEEP_STATE=0
MODE=up

while [ $# -gt 0 ]; do
  case "$1" in
    up | down) MODE=$1; shift ;;
    --live) LLM_URL=$2; shift 2 ;;
    --model) LLM_MODEL=$2; shift 2 ;;
    --host) HOST=$2; shift 2 ;;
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
# `python3` on Windows is often the Microsoft Store stub that opens a store page instead of
# running; any real interpreter on PATH will do for the JSON one-liners below.
PY=python3
if ! "$PY" -c 'import sys' >/dev/null 2>&1; then
  PY=python
fi

# Each service gets its own session, and the child writes its own pid: `uv run` and `npm`
# both spawn children, so killing the parent pid alone leaves a listener behind.
start_group() {
  local log=$1 pid_file=$2
  shift 2
  # Git Bash on Windows has no `setsid`: the service then shares this script's group, and
  # `down` stops it by its own pid instead of by group.
  if command -v setsid >/dev/null 2>&1; then
    setsid bash -c 'echo $$ >"$1"; shift; exec "$@"' _ "$pid_file" "$@" >"$log" 2>&1 &
  else
    bash -c 'echo $$ >"$1"; shift; exec "$@"' _ "$pid_file" "$@" >"$log" 2>&1 &
  fi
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

# The API refuses to bind a non-loopback host with auth off (docs/SECURITY.md, F-08). A LAN
# demo is a real deployment of the same guard, so it runs in `token` mode: the checker pastes
# the printed key into the «Ключ доступа» screen. Scopes cover the demo: ask, search, ingest,
# sessions, and `feedback:read` for the Quality Service desk.
DEMO_TOKEN=
case "$HOST" in
  127.0.0.1 | ::1 | localhost) ;;
  *)
    export OCRAG_AUTH=token
    TOKENS_FILE=${TOKENS_FILE:-$STATE_DIR/tokens.txt}
    export OCRAG_AUTH_TOKENS_FILE=$TOKENS_FILE
    # The only proxy is Vite, and it connects over loopback. LAN clients reach the socket
    # directly, so their X-Forwarded-* headers stay untrusted; never widen this to 0.0.0.0/0.
    export OCRAG_TRUSTED_PROXIES=${OCRAG_TRUSTED_PROXIES:-127.0.0.1}
    if [ "$KEEP_STATE" -eq 0 ] || [ ! -s "$TOKENS_FILE" ]; then
      DEMO_TOKEN=$("$PY" -c 'import secrets; print(secrets.token_urlsafe(24))')
      printf '%s scopes=ask,search,ingest,sessions:read,sessions:write,feedback:read\n' \
        "$DEMO_TOKEN" >"$TOKENS_FILE"
      chmod 600 "$TOKENS_FILE"
    else
      DEMO_TOKEN=$(awk 'NF && $1 !~ /^#/ {print $1; exit}' "$TOKENS_FILE")
    fi
    ;;
esac

auth_header=()
if [ -n "$DEMO_TOKEN" ]; then
  auth_header=(-H "Authorization: Bearer $DEMO_TOKEN")
fi

ask_url="http://127.0.0.1:$API_PORT/v1/healthz"
api_args=(python scripts/demo_stand.py --host "$HOST" --port "$API_PORT" --state-dir "$STATE_DIR/state")
if [ -n "$LLM_URL" ]; then
  api_args+=(--llm-url "$LLM_URL" --llm-model "$LLM_MODEL")
  wait_for=240
  echo "[demo] live model: $LLM_MODEL at $LLM_URL"
else
  wait_for=60
  # The stub answers in one chunk; pace it so the stand reads as typing.
  export OCRAG_DEMO_TYPEWRITER_CPS=${OCRAG_DEMO_TYPEWRITER_CPS:-240}
  echo "[demo] deterministic stub (no GPU); pass --live URL for a real model"
fi

cd "$HERE" || exit 1
start_group "$LOG_DIR/api.log" "$STATE_DIR/api.pid" uv run "${api_args[@]}"

echo "[demo] seeding the corpus on :$API_PORT ..."
for _ in $(seq 1 $((wait_for * 2))); do
  if curl -fsS -m 1 "${auth_header[@]}" "$ask_url" >/dev/null 2>&1; then
    break
  fi
  if ! kill -0 "$(cat "$STATE_DIR/api.pid")" 2>/dev/null; then
    echo "[demo] API exited during seeding; tail of $LOG_DIR/api.log:" >&2
    tail -20 "$LOG_DIR/api.log" >&2
    exit 1
  fi
  sleep 0.5
done
if ! curl -fsS -m 2 "${auth_header[@]}" "$ask_url" >/dev/null 2>&1; then
  echo "[demo] API did not become healthy in ${wait_for}s; see $LOG_DIR/api.log" >&2
  exit 1
fi

if [ -d "$HERE/apps/web/node_modules" ]; then
  (
    cd "$HERE/apps/web" || exit 1
    OCRAG_API="http://127.0.0.1:$API_PORT" \
      start_group "$LOG_DIR/web.log" "$STATE_DIR/web.pid" \
      npm run dev -- --host "$HOST" --port "$WEB_PORT"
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

# The seeder runs inside the API process and finishes after the health check: a banner read
# once, at the first healthy second, said «0 tickets» over a desk that showed two a moment
# later. Wait until the corpus and the seeded tickets are both there, then read the counts.
#
# `count_of` takes a word, not an expression: a `p["items"]` written at the call site would
# be parsed by the shell before Python ever saw it.
count_of() {
  local kind=$1 value
  case $kind in
    documents)
      value=$(curl -fsS -m 5 "${auth_header[@]}" "http://127.0.0.1:$API_PORT/v1/documents?limit=100" 2>/dev/null |
        "$PY" -c 'import json,sys; print(len(json.load(sys.stdin)["documents"]))' 2>/dev/null)
      ;;
    tickets)
      value=$(curl -fsS -m 5 "${auth_header[@]}" "http://127.0.0.1:$API_PORT/v1/quality-tickets" 2>/dev/null |
        "$PY" -c 'import json,sys; p=json.load(sys.stdin); print(p["open_count"]+p["resolved_count"])' 2>/dev/null)
      ;;
  esac
  echo "${value:-0}"
}
for _ in $(seq 1 240); do
  if [ "$(count_of documents)" -ge 4 ] && [ "$(count_of tickets)" -ge 3 ]; then
    break
  fi
  sleep 0.5
done

docs=$(curl -fsS -m 5 "${auth_header[@]}" "http://127.0.0.1:$API_PORT/v1/documents?limit=100" |
  "$PY" -c 'import json,sys; d=json.load(sys.stdin)["documents"]; print(len(d), sum(x["chunks"] for x in d))' 2>/dev/null)
tickets=$(curl -fsS -m 5 "${auth_header[@]}" "http://127.0.0.1:$API_PORT/v1/quality-tickets" |
  "$PY" -c 'import json,sys; p=json.load(sys.stdin); print(p["open_count"]+p["resolved_count"])' 2>/dev/null)

if [ "$HOST" = "0.0.0.0" ]; then
  # Skip container, VPN and tunnel interfaces: their addresses are not reachable from the
  # neighbour's laptop, and a banner of fourteen URLs reads as a broken stand.
  open_hosts=$(ip -4 -o addr show scope global 2>/dev/null |
    awk '$2 !~ /^(lo|docker|br-|veth|tailscale|tun|mihomo|wg)/ {sub(/\/.*/, "", $4); print $4}')
  if [ -z "$open_hosts" ]; then
    open_hosts=$(hostname -I 2>/dev/null | tr ' ' '\n' |
      grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' || true)
  fi
  if [ -z "$open_hosts" ] && command -v ipconfig >/dev/null 2>&1; then
    open_hosts=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)
  fi
  [ -n "$open_hosts" ] || open_hosts=127.0.0.1
else
  open_hosts=$HOST
fi

for h in $open_hosts; do
  printf '  Web  http://%s:%s   (чат, /quality)\n' "$h" "$WEB_PORT"
  printf '  API  http://%s:%s   (healthz, /v1/ask)\n' "$h" "$API_PORT"
done
if [ -n "$DEMO_TOKEN" ]; then
  printf '  Ключ %s\n        (вставьте на экране «Ключ доступа»)\n' "$DEMO_TOKEN"
fi

cat <<EOF

  Документов: ${docs% *} (${docs#* } чанков), обращений: $tickets
  Logs $LOG_DIR

EOF
# The access line is the mode's, not the script's: the loopback stand runs with auth off and
# was telling the reader to paste a key that had never been printed.
if [ -n "$DEMO_TOKEN" ]; then
  cat <<EOF
  Доступ только по ключу (OCRAG_AUTH=token): вставьте ключ на экране «Ключ доступа».
  Если порт занят, добавьте --api-port 8010 --web-port 5180.

EOF
else
  cat <<EOF
  Доступ без ключа (OCRAG_AUTH=off, только loopback). С другого устройства в сети:
  bash labs/hackathon-ii-kuznitsa/demo.sh --host 0.0.0.0
  Если порт занят, добавьте --api-port 8010 --web-port 5180.

EOF
fi
cat <<EOF

  Сценарий: labs/hackathon-ii-kuznitsa/DEMO.md

  Ctrl-C останавливает стенд; bash labs/hackathon-ii-kuznitsa/demo.sh down гасит
  осиротевшие процессы.

EOF

trap cleanup EXIT INT TERM
tail -n 0 -f "$LOG_DIR/api.log" "$LOG_DIR/web.log" 2>/dev/null
