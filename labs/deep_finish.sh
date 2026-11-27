#!/usr/bin/env bash
# From a finished (or half-finished) hub run to a servable artefact, in one command.
#
# The steps are not exotic - pick the checkpoint, merge, quantize, prove it answers - but they
# are four different tools and three different failure shapes, and doing them by hand at 4 a.m.
# is how a run ends the night without a single file anyone can load. The proof is the point:
# a GGUF that quantizes cleanly can still fail on the box (an arch the build does not know, a
# template that expects tools that were not passed), and that is discovered here, not later.
#
#   bash labs/deep_finish.sh --repo p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2 --out ~/lfm3-deep
#   bash labs/deep_finish.sh --repo ... --step 120      # a named checkpoint instead of the best
#
# Exit 0 only if the smoke request came back with an answer or a tool call.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

REPO=""
OUT=$HOME/lfm3-deep
STEP=""
QUANTS=${QUANTS:-Q8_0,Q4_K_M}
PORT=${PORT:-8099}

while [ $# -gt 0 ]; do
    case "$1" in
        --repo) REPO=$2; shift 2 ;;
        --out) OUT=$2; shift 2 ;;
        --step) STEP=$2; shift 2 ;;
        --quants) QUANTS=$2; shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
[ -n "$REPO" ] || { echo "--repo is required" >&2; exit 2; }

if [ -z "$STEP" ]; then
    line=$(uv run python labs/lfm3_best.py --repo "$REPO") || exit 1
    echo "$line" | grep -v '^BEST'
    STEP=$(echo "$line" | sed -n 's/^BEST checkpoint-\([0-9]*\) .*/\1/p')
    [ -n "$STEP" ] || { echo "no BEST line from lfm3_best.py" >&2; exit 1; }
fi
CKPT="checkpoint-$STEP"
echo "checkpoint: $CKPT"

# The adapter is 16M params: it is worth pulling fresh even if a stale copy is around, because
# a run that resumed overwrote checkpoints and a cached one can be a different step's weights.
rm -rf "${TMPDIR:-/tmp}/deep-ckpt-$STEP"
uv run --with huggingface_hub python - "$REPO" "$CKPT" "${TMPDIR:-/tmp}/deep-ckpt-$STEP" <<'PY' || exit 1
import sys

from huggingface_hub import snapshot_download

repo, name, target = sys.argv[1], sys.argv[2], sys.argv[3]
snapshot_download(repo, local_dir=target, allow_patterns=[f"{name}/*"])
print(f"pulled {name} -> {target}")
PY
ADAPTER="${TMPDIR:-/tmp}/deep-ckpt-$STEP/$CKPT"

uv run --with peft --with transformers --with safetensors \
    # The merge needs torch, and the Mac's repo environment has none by design: the training
    # stack lives on the card. A dedicated env keeps merge and convert on the Mac anyway.
    #   uv venv ~/.venvs/merge && VIRTUAL_ENV=~/.venvs/merge uv pip install torch transformers peft
    #   PYTHON=~/.venvs/merge/bin/python bash labs/deep_finish.sh ...
    ${PYTHON:-python} labs/lfm3_gguf.py --adapter "$ADAPTER" --out "$OUT" \
    --tag "deep-p$STEP" --quants "$QUANTS" || exit 1

GGUF=$(ls "$OUT"/LFM3-1.7B-deep-p"$STEP"-Q4_K_M.gguf 2>/dev/null ||
    ls "$OUT"/LFM3-1.7B-deep-p"$STEP"-Q8_0.gguf 2>/dev/null)
[ -n "$GGUF" ] || { echo "no quantized file in $OUT" >&2; exit 1; }

# Prove it answers, through the same door the eval uses: chat completions with the run's own
# system prompt and the search tool, so a template that wants tools is exercised now.
LLAMA_SERVER=${LLAMA_SERVER:-$HOME/work/llama.cpp-conv/build-m/bin/llama-server}
"$LLAMA_SERVER" -m "$GGUF" --jinja --chat-template-file "$OUT"/merged/chat_template.jinja \
    -c 8192 -ngl 99 --port "$PORT" --host 127.0.0.1 --no-warmup >>"$OUT/smoke.log" 2>&1 &
SMOKE_PID=$!
trap 'kill $SMOKE_PID 2>/dev/null' EXIT

for _ in $(seq 1 60); do
    [ "$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/health")" = 200 ] && break
    sleep 1
done

uv run python - "$PORT" <<'PY' || exit 1
import json
import pathlib
import sys
import urllib.request

port = sys.argv[1]
rows = pathlib.Path.home() / ".cache/ocrrag/sft/dataset/deep-v1.1/val.jsonl"
row = json.loads(rows.read_text().splitlines()[0])
messages = [m for m in row["prompt"] if m.get("role") in ("system", "user")][:2]
body = {
    "messages": messages,
    "tools": row.get("tools"),
    "max_tokens": 160,
    "temperature": 0.0,
    "chat_template_kwargs": row.get("chat_template_kwargs") or {},
}
request = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/chat/completions",
    data=json.dumps(body, ensure_ascii=False).encode(),
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(request, timeout=600) as response:
    message = json.loads(response.read())["choices"][0]["message"]
text = (message.get("content") or "").strip()
calls = message.get("tool_calls") or []
if not text and not calls:
    print("smoke failed: empty answer and no tool call")
    raise SystemExit(1)
print(f"smoke ok: {'tool call ' + calls[0]['function']['name'] if calls else text[:120]!r}")
PY

echo "artefacts in $OUT:"
ls -lh "$OUT"/*.gguf | awk '{print "  " $9, $5}'
