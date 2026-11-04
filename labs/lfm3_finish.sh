#!/bin/bash
# From "the run is over" to "here are the numbers", unattended.
#
# The nightly chain, in the order it must happen, with a timeout on every step so a hang is a
# failure and not a mystery at breakfast:
#   1. which checkpoint is best  - across sessions, not the last session's opinion
#   2. download it               - 64 MiB, not the 3.4 GiB base the Mac already has
#   3. merge + F16 + Q8_0 + Q4_K_M
#   4. serve Q8_0, ask the test split, score it per kind
#   5. serve Q4_K_M, the same
#
# Nothing here trains and nothing here decides: the numbers are printed for a human to read in the
# morning, and the artefacts are left where the next step expects them.
set -u
cd "$(dirname "$0")/.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v4}
TAG=${TAG:-v4}
OUT=${OUT:-$HOME/.cache/ocrrag/lfm3/$TAG-gguf}
ROWS=${ROWS:-$HOME/.cache/ocrrag/sft/dataset/plain-v2-trl/test.jsonl}
EVAL_DIR=${EVAL_DIR:-$HOME/.cache/ocrrag/eval}
LLAMA=${LLAMA:-$HOME/work/llama.cpp-conv/build-m/bin}
WORK=$(mktemp -d /tmp/lfm3-finish.XXXXXX)
say() { echo "[$(date +%H:%M:%S)] $*"; }
trap 'rm -rf "$WORK"; [ -n "${SERVER:-}" ] && kill "$SERVER" 2>/dev/null' EXIT

say "1/5 best checkpoint of $HUB"
BEST=$(timeout 900 uv run python labs/lfm3_best.py --repo "$HUB" | tee /dev/stderr \
  | sed -n 's/^BEST \([^ ]*\) .*/\1/p' | tail -1)
[ -n "$BEST" ] || { say "no checkpoint found - nothing to do"; exit 1; }
say "best=$BEST"

say "2/5 download $BEST"
timeout 1200 uv run python - "$HUB" "$BEST" "$WORK" <<'PY' || { say "download failed"; exit 1; }
import sys
from huggingface_hub import snapshot_download
repo, name, work = sys.argv[1:4]
print("into", snapshot_download(repo, allow_patterns=[f"{name}/*"], local_dir=work))
PY
[ -d "$WORK/$BEST" ] || { say "$WORK/$BEST is not there after the download"; exit 1; }

say "3/5 merge, F16, Q8_0, Q4_K_M -> $OUT"
timeout 3600 uv run --with torch --with peft --with transformers --with safetensors \
  python labs/lfm3_gguf.py --adapter "$WORK/$BEST" --out "$OUT" --quants Q8_0,Q4_K_M 2>&1 | tail -8 \
  || { say "conversion failed"; exit 1; }

serve() {  # file, port
  "$LLAMA/llama-server" -m "$1" -ngl 99 -c 8192 -np 1 --jinja --temp 0 --port "$2" \
    >>"$WORK/server-$2.log" 2>&1 &
  SERVER=$!
  for _ in $(seq 1 90); do
    curl -sf "http://127.0.0.1:$2/health" >/dev/null 2>&1 && return 0
    sleep 2
  done
  say "server on :$2 never became healthy; log tail:"; tail -5 "$WORK/server-$2.log"
  return 1
}

for quant in Q8_0:8092 Q4_K_M:8093; do
  name=${quant%%:*}; port=${quant##*:}
  file="$OUT/LFM3-1.7B-plain-$name.gguf"
  [ -f "$file" ] || { say "$file is missing"; exit 1; }
  say "4/5 serve $name on :$port"
  serve "$file" "$port" || exit 1
  say "ask the test split ($(wc -l <"$ROWS") rows) of $name"
  timeout 7200 uv run python labs/lfm3_eval.py --rows "$ROWS" \
    --endpoint "http://127.0.0.1:$port" --out "$EVAL_DIR/$TAG-$name-test.jsonl" 2>&1 | tail -14
  kill "$SERVER" 2>/dev/null; wait "$SERVER" 2>/dev/null; SERVER=
done

say "5/5 report"
timeout 300 uv run python labs/lfm3_report.py \
  "$EVAL_DIR/$TAG-Q8_0-test.jsonl" "$EVAL_DIR/$TAG-Q4_K_M-test.jsonl" \
  --label "$TAG Q8_0" --label "$TAG Q4_K_M" 2>&1 | tail -40
say "done; artefacts in $OUT and $EVAL_DIR/$TAG-*-test.jsonl"
