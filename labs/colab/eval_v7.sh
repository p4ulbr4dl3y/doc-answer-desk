#!/bin/bash
# The behavioural eval of a quant, run so that a single wedged request does not become a result.
#
# What went wrong last time, in order, because each part shaped this script:
#   1. two llama-servers were started in one loop over quants and the first one's `kill` was not
#      enough to free Metal before the second loaded -> the second answered HTTP 500 on request one;
#   2. one prompt made the server stop answering for ten minutes, `httpx.Client(timeout=600)` raised,
#      and the run ended at row 19 of 108;
#   3. the report was then built from the 19 rows that had landed, and printed percentages as if they
#      described the test.
#
# So: one server at a time, `/health` before the first request and after every attempt, the port is
# polled until it is actually free, and `--out` is its own resume source, so every attempt
# one stopped. A quant whose count stops moving for two attempts is reported as partial and named, and
# the exit code says so - "19 of 108" must never look like "108".
#
#   bash labs/colab/eval_v7.sh [Q8_0 Q4_K_M]
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

TAG=${TAG:-v7}
ROWS=${ROWS:-$HOME/.cache/ocrrag/sft/dataset/plain-v2-trl-v7/test.jsonl}
GGUF=${GGUF:-$HOME/.cache/ocrrag/lfm3/$TAG-gguf}
OUT=${OUT:-$HOME/.cache/ocrrag/eval}
LLAMA=${LLAMA:-$HOME/work/llama.cpp-conv/build-m/bin}
LOG=$HOME/.cache/ocrrag/lfm3/eval-$TAG.log
mkdir -p "$OUT" "$(dirname "$LOG")"
say() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }
total=$(rg -c "" "$ROWS")
say "тест $ROWS ($total строк), gguf $GGUF"

port_free() { ! curl -sf -m 2 "http://127.0.0.1:$1/health" >/dev/null 2>&1; }
wait_free() {
  for _ in $(seq 1 30); do port_free "$1" && return 0; sleep 2; done
  return 1
}
serve() { # file port
  "$LLAMA/llama-server" -m "$1" -ngl 99 -c 8192 -np 1 --jinja --temp 0 --port "$2" \
    >>"$OUT/server-$2-$TAG.log" 2>&1 &
  SERVER=$!
  for _ in $(seq 1 60); do
    curl -sf -m 3 "http://127.0.0.1:$2/health" >/dev/null 2>&1 && return 0
    kill -0 "$SERVER" 2>/dev/null || { say "сервер :$2 умер при старте"; tail -5 "$OUT/server-$2-$TAG.log"; return 1; }
    sleep 2
  done
  say "сервер :$2 не поднялся за 120 с"; tail -5 "$OUT/server-$2-$TAG.log"; return 1
}
stop_server() {
  [ -n "${SERVER:-}" ] && kill -TERM "$SERVER" 2>/dev/null && wait "$SERVER" 2>/dev/null
  SERVER=
}

rc_all=0
for spec in "$@"; do
  quant=${spec%%:*}
  port=${spec##*:}
  file=$GGUF/LFM3-1.7B-plain-$quant.gguf
  out=$OUT/$TAG-$quant${SUFFIX:-}-test.jsonl
  [ -s "$file" ] || { say "$quant: нет $file"; rc_all=1; continue; }

  say "=== $quant на :$port, до 6 попыток, файл $out"
  wait_free "$port" || { say "порт :$port занят — пропускаю $quant"; rc_all=1; continue; }
  stop_server
  serve "$file" "$port" || { rc_all=1; continue; }

  before=-1
  for attempt in 1 2 3 4 5 6; do
    have=$( [ -f "$out" ] && rg -c "" "$out" || echo 0 )
    say "попытка $attempt: уже $have из $total"
    [ "$have" -ge "$total" ] && break
    timeout 5400 uv run python labs/lfm3_eval.py --rows "$ROWS" --endpoint "http://127.0.0.1:$port" \
      --out "$out" >>"$LOG" 2>&1
    code=$?
    [ "$code" -ne 0 ] && say "  lfm3_eval вышел с кодом $code"
    now=$( [ -f "$out" ] && rg -c "" "$out" || echo 0 )
    say "  стало $now из $total"
    # A wedged server answers nothing at all; restarting it is cheaper than waiting out another 600 s.
    if ! curl -sf -m 5 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
      say "  сервер :$port не отвечает — перезапускаю"
      stop_server
      wait_free "$port" || true
      serve "$file" "$port" || break
    fi
    [ "$now" -ge "$total" ] && break
    [ "$now" -eq "$before" ] && [ "$attempt" -ge 3 ] && { say "  счёт не двигается две попытки — останавливаюсь"; break; }
    before=$now
  done
  stop_server
  wait_free "$port" || say "  порт :$port всё ещё занят"
  final=$( [ -f "$out" ] && rg -c "" "$out" || echo 0 )
  if [ "$final" -ge "$total" ]; then say "$quant: $final/$total — полный"; else say "$quant: $final/$total — НЕПОЛНЫЙ"; rc_all=1; fi
done

say "отчёт"
files=""; labels=""
for quant in Q8_0 Q4_K_M; do
  f="$OUT/$TAG-$quant${SUFFIX:-}-test.jsonl"
  [ -s "$f" ] && files="$files $f" && labels="$labels $TAG-$quant"
done
if [ -n "$files" ]; then
  # shellcheck disable=SC2086  # the list is built here, and bash 3.2 has no arrays worth the noise
  timeout 300 uv run python labs/lfm3_report.py $files $(for l in $labels; do printf -- "--label %s " "$l"; done) \
    2>&1 | tee -a "$LOG" || true
fi
say "готово, rc=$rc_all"
exit "$rc_all"
