#!/usr/bin/env bash
# Bring a stand up on the rented box from the Mac: source, rows, server, run, results.
#
# One command, because a rig that needs five remembered steps is a rig nobody reruns. It skips
# whatever is already done, and every step says what it skipped:
#
#   1. packs `labs/` + `packages/` and uploads them; `pip install -e` runs only when the tarball's
#      hash changed, because reinstalling on every call costs a minute and hides nothing;
#   2. puts the rows on the box - from the Hub (`hf:<repo>:<path>`) or from a local file;
#   3. starts `llama-server` for `--tag` if the box's :8083 is not answering, and the
#      answering-stub environment when the stand only answers;
#   4. runs `labs/colab/stand.sh` there as a detached job (it survives the client's connection) and
#      waits for it;
#   5. pulls the JSONL and its summary back to /tmp/eval-search/ and prints the summary.
#
#   bash labs/colab/eval.sh --rows hf:p4ulbr4dl3y/ocrrag-deep-env:plain-v9-trl/val.jsonl \
#        --tag v9 --shards 4 --name v9-val
#   bash labs/colab/eval.sh --local-rows /tmp/eval-search/hybrid-v2.jsonl --tag v9 --name hybrid-v2
#
# `--mode search` needs the environment reachable *from the box*: reverse the tunnel
# (`bash labs/colab/tunnel.sh reverse`) and pass `--env-url http://127.0.0.1:9101`.
#
# Ports. `colabx` has no port-forward of its own; the tunnel is `labs/colab/tunnel.sh`, and this
# script does not need it - the clients run inside the box. That is also why the health checks
# below ask the box, not the Mac: the Mac's own :8083 would answer for a server it does not have.
set -uo pipefail

ACC=${ACC:-pb}
SESSION=${SESSION:-main-t4}
REPO=${REPO:-$HOME/ocrrag}
BOX=${BOX:-/content}
TAG=${TAG:-v9}
SHARDS=${SHARDS:-4}
MODE=${MODE:-answer}
LIMIT=${LIMIT:-0}
NAME=""
ENV_URL=${ENV_URL:-stub}
HUB_ENV=${HUB_ENV:-p4ulbr4dl3y/ocrrag-deep-env}
HUB_GGUF=${HUB_GGUF:-p4ulbr4dl3y/ocrrag-lfm3-plain-gguf}
MODEL_DIR=${MODEL_DIR:-/content/models}
OUT_DIR=${OUT_DIR:-/tmp/eval-search}
WAIT=${WAIT:-3600}
STATE=${STATE:-$HOME/.cache/ocrrag/colab-eval}
ROWS=""
LOCAL_ROWS=""

while [ $# -gt 0 ]; do
    case "$1" in
        --rows) ROWS="$2"; shift 2 ;;
        --local-rows) LOCAL_ROWS="$2"; shift 2 ;;
        --tag) TAG="$2"; shift 2 ;;
        --shards) SHARDS="$2"; shift 2 ;;
        --mode) MODE="$2"; shift 2 ;;
        --limit) LIMIT="$2"; shift 2 ;;
        --name) NAME="$2"; shift 2 ;;
        --env-url) ENV_URL="$2"; shift 2 ;;
        --wait) WAIT="$2"; shift 2 ;;
        --box) BOX="$2"; shift 2 ;;
        *) echo "unknown flag: $1" >&2; exit 2 ;;
    esac
done

[ -n "$ROWS$LOCAL_ROWS" ] || { echo "нет --rows (hf:<repo>:<path>) или --local-rows <файл>" >&2; exit 2; }
[ -d "$REPO/labs/colab" ] || { echo "нет $REPO/labs/colab: --repo указывает на корень клона" >&2; exit 2; }
NAME=${NAME:-$TAG-$MODE}
export PATH="$HOME/.local/bin:$PATH"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
mkdir -p "$OUT_DIR" "$STATE"

colab() { colabx -a "$ACC" -s "$SESSION" "$@"; }
box() { colab sh "$1" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("stdout",""), end="")'; }
box_up() { box "curl -sf -m 3 http://127.0.0.1:$1/health" | grep -q .; }
driver() { # driver <name> <args...>: a job is a python file with no arguments, so args go here
    local name="$1"; shift
    local file="$STATE/$name.py"
    {
        echo "import subprocess, sys"
        printf 'args = [%s]\n' "$(printf '"%s", ' "$@")"
        echo "print(' '.join(args), flush=True)"
        echo "raise SystemExit(subprocess.call(args))"
    } >"$file"
    echo "$file"
}

echo "== 1/5 исходники =="
SRC=/tmp/ocrrag-src.tgz
tar czf "$SRC" --exclude='__pycache__' --exclude='*.pyc' --exclude='.venv' \
    -C "$REPO" labs packages pyproject.toml 2>/dev/null || { echo "tar упал" >&2; exit 1; }
SHA=$(shasum -a 256 "$SRC" | cut -d' ' -f1)
if [ "$(cat "$STATE/src.sha" 2>/dev/null || true)" = "$SHA" ]; then
    echo "исходники те же ($SHA), не заливаю"
else
    colab put "$SRC" "$BOX/ocrrag-src.tgz" >/dev/null || { echo "put упал" >&2; exit 1; }
    box "cd $BOX && rm -rf labs packages pyproject.toml && tar xzf ocrrag-src.tgz 2>/dev/null && \
        pip install -q -e packages/core -e packages/lib-answer -e packages/lib-llm \
        -e packages/lib-uocr-format -e packages/plugin-answerer-agent \
        -e packages/plugin-answerer-plain && echo INSTALLED" >/dev/null
    echo "$SHA" >"$STATE/src.sha"
fi

echo "== 2/5 строки =="
if [ -n "$LOCAL_ROWS" ]; then
    BOX_ROWS="$BOX/data/$(basename "$LOCAL_ROWS")"
    colab put "$LOCAL_ROWS" "$BOX_ROWS" >/dev/null || { echo "put строк упал" >&2; exit 1; }
else
    case "$ROWS" in
        hf:*) spec=${ROWS#hf:}; hub=${spec%%:*}; path=${spec#*:}
              BOX_ROWS="$BOX/data/$path"
              box "python - <<'PY'
from huggingface_hub import hf_hub_download
token = open('$BOX/.hf_token').read().strip()
print(hf_hub_download('$hub', '$path', repo_type='dataset', token=token, local_dir='$BOX/data'))
PY" >/dev/null || { echo "не скачал строки с хаба" >&2; exit 1; } ;;
        *) echo "--rows принимает hf:<repo>:<path>, иначе --local-rows <файл>" >&2; exit 2 ;;
    esac
fi
echo "строки: $BOX_ROWS ($(box "wc -l < $BOX_ROWS" | tr -d ' ') строк)"

echo "== 3/5 сервер и среда =="
MODEL="$MODEL_DIR/$TAG/LFM3-1.7B-plain-Q4_K_M.gguf"
if box_up 8083; then
    echo "модель уже отвечает на :8083"
else
    box "test -f $MODEL && echo yes" | grep -q yes || box "python - <<'PY'
from huggingface_hub import hf_hub_download
token = open('$BOX/.hf_token').read().strip()
print(hf_hub_download('$HUB_GGUF-$TAG', 'LFM3-1.7B-plain-Q4_K_M.gguf', token=token,
                      local_dir='$MODEL_DIR/$TAG'))
PY" >/dev/null
    colab job start "$(driver serve-$TAG python $BOX/labs/colab/serve_gguf.py \
        --model "$MODEL" --port 8083 --ctx 32768 --slots "$SHARDS")" --name "serve-$TAG" >/dev/null 2>&1
    for _ in $(seq 1 40); do
        box_up 8083 && break
        sleep 5
    done
    box_up 8083 || { echo "модель не поднялась: colabx -a $ACC job logs serve-$TAG" >&2; exit 1; }
fi
echo "модель: $MODEL (:8083, slots $SHARDS)"

if [ "$ENV_URL" = "stub" ]; then
    # An answering stand never calls `/tool_call`: the stub refuses it loudly instead of pretending,
    # so a run that starts searching fails instead of scoring the stub.
    box "echo $TAG-stub-token > $BOX/.env.token" >/dev/null
    if box_up 9101; then
        echo "среда: stub уже на :9101"
    else
        colab job start "$REPO/labs/colab/env_stub.py" --name env-stub >/dev/null 2>&1
        for _ in $(seq 1 12); do box_up 9101 && break; sleep 2; done
        box_up 9101 || { echo "stub не поднялся" >&2; exit 1; }
        echo "среда: stub на :9101"
    fi
    ENV_BOX="http://127.0.0.1:9101"
else
    ENV_BOX="$ENV_URL"
    echo "среда: $ENV_BOX (должна быть видна из бокса)"
fi

echo "== 4/5 прогон =="
BOX_OUT="$BOX/runs/$NAME.jsonl"
colab job start "$(driver "stand-$NAME" bash "$BOX/labs/colab/stand.sh" \
    --rows "$BOX_ROWS" --out "$BOX_OUT" --shards "$SHARDS" --mode "$MODE" --limit "$LIMIT" \
    --env "$ENV_BOX" --token-file "$BOX/.env.token" --repo "$BOX")" --name "stand-$NAME" >/dev/null 2>&1 \
    || { echo "job start упал" >&2; exit 1; }
colab job wait "stand-$NAME" --timeout "$WAIT" 2>&1 | tail -45

echo "== 5/5 результаты =="
colab get "$BOX_OUT" "$OUT_DIR/$NAME.jsonl" >/dev/null 2>&1 || echo "jsonl не забрал" >&2
colab get "$BOX_OUT.summary.json" "$OUT_DIR/$NAME.summary.json" >/dev/null 2>&1 || true
[ -f "$OUT_DIR/$NAME.summary.json" ] && cat "$OUT_DIR/$NAME.summary.json"
echo "локально: $OUT_DIR/$NAME.jsonl"
