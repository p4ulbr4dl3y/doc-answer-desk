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
# A sampler run (best-of-N, RS) passes `--temperature 0.7`; the default is greedy, and greedy
# answers the same row the same way, so five greedy runs are one run paid five times.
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
# One shard by default: four concurrent 9.4k-token prefills share the server's batch and each waits
# ~5x longer (p50 6.6 s against 1.2 s on a T4), while the answers come out identical. Shard short
# prompts, not folded windows. See docs/experiments/2026-11-09-v2-hybrid-seam.md.
SHARDS=${SHARDS:-1}
# Pinned: b11925 cannot load `lfm3` ("unknown model architecture"), b12192 can. `colabx env`
# reads it from the environment, and `serve_gguf.py` is told the same tag below.
LLAMA_TAG=${LLAMA_TAG:-b12192}
SERVE_CTX=${SERVE_CTX:-}
# SERVE_CTX stays empty unless a run needs more than `slots * 12288` per slot (search mode with
# thinking and tool calls). `CTX` below is a different thing: what the live server reports.
MODE=${MODE:-answer}
LIMIT=${LIMIT:-0}
TEMPERATURE=${TEMPERATURE:-}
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
        --temperature) TEMPERATURE="$2"; shift 2 ;;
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
# A `colabx` call hiccups while the box is busy: the same `sh`/`put` that answered in four seconds
# times out at sixty, and a run that treats that as a failed put dies after the ten-minute install.
# One timeout is not a failure - three are.
box() {
    local i json
    for i in 1 2 3; do
        # Short and repeated beats long and patient: while the box loads a model, a 30-second
        # `sh` fails in 30 seconds, where the default one sits there for minutes.
        json=$(colab sh --timeout 30 --retries 2 "$1" 2>&1) || {
            echo "  sh не прошёл (попытка $i): $(printf '%s' "$json" | tail -c 200)" >&2
            sleep 5
            continue
        }
        printf '%s' "$json" | python3 -c '
import json, sys
try:
    ok = bool(json.load(sys.stdin).get("ok"))
except Exception:
    ok = False
raise SystemExit(0 if ok else 1)' || { sleep 5; continue; }
        printf '%s' "$json" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("stdout",""), end="")'
        return 0
    done
    return 1
}
put() { # put <local> <remote> - and say *why* it failed: a swallowed detail cost a rerun
    local i out
    for i in 1 2 3 4 5 6; do
        out=$(colab put --timeout 120 --attempts 2 "$1" "$2" 2>&1) && return 0
        echo "  put не прошёл (попытка $i): $(printf '%s' "$out" | tail -c 160)" >&2
        sleep 10
    done
    return 1
}
box_up() { box "curl -sf -m 3 http://127.0.0.1:$1/health" | grep -q .; }
jstart() { # jstart <driver-file> <name> - the same hiccup, and `job start` is idempotent: retry
    local i
    for i in 1 2 3; do
        colab job start "$1" --name "$2" >/dev/null 2>&1 && return 0
        sleep 5
    done
    return 1
}
await_job() { # await_job <name> <iterations> - poll a detached box job, 10 s per iteration
    local name=$1 iters=$2 state=missing code=-1 _ out=
    for _ in $(seq 1 "$iters"); do
        # `job ls` itself comes back empty on a busy box (the client gives up, the box is fine):
        # say so instead of spinning silently for the whole budget.
        if ! out=$(colab job ls 2>/dev/null); then
            echo "  job ls не ответил (попытка $_ из $iters)" >&2
            sleep 10
            continue
        fi
        read -r state code <<<"$(printf '%s' "$out" | python3 -c '
import json, sys
job = {j["job"]: j for j in json.load(sys.stdin)["jobs"]}.get(sys.argv[1]) or {}
code = job.get("exit_code")
print(job.get("state", "missing"), -1 if code is None else code)
' "$name")"
        [ "$state" = done ] && break
        sleep 10
    done
    if [ "$state" != done ] || [ "$code" != 0 ]; then
        echo "задача $name не встала (state=$state, code=$code): colabx -a $ACC job logs $name" >&2
        return 1
    fi
    return 0
}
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
# The state file records what was uploaded, and a rented box can simply vanish under a run
# ("no session"), taking `/content` with it: the recorded SHA then says "already there" while the
# box has nothing. So ask the box, not the file.
if [ "$(cat "$STATE/src.sha" 2>/dev/null || true)" = "$SHA" ] &&
    box "test -f $BOX/labs/colab/stand.sh && test -f $BOX/packages/core/pyproject.toml && echo have" |
    grep -q have; then
    echo "исходники те же ($SHA), не заливаю"
else
    put "$SRC" "$BOX/ocrrag-src.tgz" || { echo "put упал" >&2; exit 1; }
    box "cd $BOX && rm -rf labs packages pyproject.toml && tar xzf ocrrag-src.tgz 2>/dev/null && \
        echo extracted" >/dev/null || { echo "распаковка упала" >&2; exit 1; }
    # `pip install -e` of seven packages is minutes of silence on a two-vCPU box, and one `sh` call
    # that long has already wedged the session twice (the call never returns, the box looks dead to
    # the watcher, and the whole chain stalls at `1/5`). So it goes as a detached job and the loop
    # below only polls it.
    echo "  пакеты на боксе (pip -e, отдельной задачей, до ~20 мин)"
    jstart "$(driver install-${SHA:0:12} python3 -m pip install -q \
        -e $BOX/packages/core -e $BOX/packages/lib-answer -e $BOX/packages/lib-llm \
        -e $BOX/packages/lib-uocr-format -e $BOX/packages/plugin-answerer-agent \
        -e $BOX/packages/plugin-answerer-plain)" "install-${SHA:0:12}" \
        || { echo "установка не запустилась" >&2; exit 1; }
    await_job "install-${SHA:0:12}" 120 || exit 1
    echo "$SHA" >"$STATE/src.sha"
fi

# The box needs a hub token for the model and for the rows, and a rented box that vanished takes
# `/content/.hf_token` with it: a fresh box has none, and the download then fails 401.
if ! box "test -f $BOX/.hf_token && echo have" | grep -q have; then
    token=$(cat "$HOME/.cache/huggingface/token" 2>/dev/null ||
        rg -o 'HF_TOKEN=\S+' "$HOME/.zshrc" 2>/dev/null | head -1 | cut -d= -f2)
    [ -n "$token" ] || { echo "нет HF-токена: ни ~/.cache/huggingface/token, ни HF_TOKEN в ~/.zshrc" >&2; exit 1; }
    printf '%s' "$token" >"$STATE/hf_token"
    put "$STATE/hf_token" "$BOX/.hf_token" || { echo "токен не залился" >&2; exit 1; }
    echo "  токен хаба на бокс"
fi

echo "== 2/5 строки =="
if [ -n "$LOCAL_ROWS" ]; then
    BOX_ROWS="$BOX/data/$(basename "$LOCAL_ROWS")"
    put "$LOCAL_ROWS" "$BOX_ROWS" || { echo "put строк упал" >&2; exit 1; }
else
    case "$ROWS" in
        hf:*) spec=${ROWS#hf:}; hub=${spec%%:*}; path=${spec#*:}
              BOX_ROWS="$BOX/data/$path"
              echo "  качаю строки с хаба"
              jstart "$(driver dlrows-${SHA:0:8} python3 $BOX/labs/colab/get_model.py \
                  --repo "$hub" --file "$path" --dir "$BOX/data" --repo-type dataset \
                  --token-file "$BOX/.hf_token")" "dlrows-${SHA:0:8}" \
                  || { echo "скачивание строк не запустилось" >&2; exit 1; }
              await_job "dlrows-${SHA:0:8}" 60 || exit 1 ;;
        *) echo "--rows принимает hf:<repo>:<path>, иначе --local-rows <файл>" >&2; exit 2 ;;
    esac
fi
echo "строки: $BOX_ROWS ($(box "wc -l < $BOX_ROWS" | tr -d ' ') строк)"

echo "== 3/5 сервер и среда =="
MODEL="$MODEL_DIR/$TAG/LFM3-1.7B-plain-Q4_K_M.gguf"
# A fresh box has neither the prelude nor llama.cpp. Without this check `serve_gguf.py` dies in its
# job log with `ModuleNotFoundError: No module named 'prelude'`, and the run dies forty `box_up`
# polls later - on a brand new box that is the first thing that happens.
# Only when the channel answers *and* the prelude is really missing: three failed `sh` calls are a
# busy box, not a bare one, and reinstalling 800 MB of llama.cpp over a hiccup helps nobody.
# The prelude is `/content/.colabx/prelude.py`, imported by scripts that put that directory on the
# path (`serve_gguf.py` does); a bare `python3 -c 'import prelude'` fails even on a ready box, and the
# false negative re-downloaded 800 MB of llama.cpp three times in one session.
if ! box "test -f $BOX/.colabx/prelude.py && test -x $BOX/.colabx/llama/llama-$LLAMA_TAG/llama-server && echo have" |
    grep -q have && box "echo alive" | grep -q alive; then
    echo "  prelude и llama.cpp $LLAMA_TAG на бокс (~800 МБ, один долгий вызов)"
    COLABX_LLAMACPP_TAG="$LLAMA_TAG" colab env --llamacpp ||
        { echo "colabx env не встал: colabx -a $ACC env --llamacpp" >&2; exit 1; }
fi
if box_up 8083; then
    echo "модель уже отвечает на :8083"
else
    # A gigabyte through one `sh` call is the same wedge as the install: detached job, then poll.
    if ! box "test -f $MODEL && echo yes" | grep -q yes; then
        echo "  качаю модель $TAG на бокс (отдельной задачей)"
        jstart "$(driver dl-${TAG}-${SHA:0:8} python3 $BOX/labs/colab/get_model.py \
            --repo "$HUB_GGUF-$TAG" --file LFM3-1.7B-plain-Q4_K_M.gguf \
            --dir "$MODEL_DIR/$TAG" --token-file "$BOX/.hf_token")" "dl-${TAG}-${SHA:0:8}" \
            || { echo "скачивание не запустилось" >&2; exit 1; }
        await_job "dl-${TAG}-${SHA:0:8}" 180 || exit 1
    fi
    # No `--ctx`: serve_gguf sizes it as `slots * 12288`, because llama.cpp *divides* the window
    # between the slots and a folded row needs ~9.4k tokens of it. A smaller one loses rows as
    # `errors` and the report then reads as a model failure.
    jstart "$(driver serve-$TAG python $BOX/labs/colab/serve_gguf.py \
        --model "$MODEL" --port 8083 --slots "$SHARDS" ${SERVE_CTX:+--ctx "$SERVE_CTX"} --tag "$LLAMA_TAG")" "serve-$TAG" \
        || { echo "сервер не запустился" >&2; exit 1; }
    for _ in $(seq 1 40); do
        box_up 8083 && break
        sleep 5
    done
    box_up 8083 || { echo "модель не поднялась: colabx -a $ACC job logs serve-$TAG" >&2; exit 1; }
fi
echo "модель: $MODEL (:8083, slots $SHARDS)"
# A server that was already up may hold a window too small for these rows: `/props` reports the
# per-slot context, and a lost row is invisible in a summary that counts it as an `error`.
# `/props` carries the whole chat template (~10 KB): a truncated envelope reads as a *failed* call, so
# the stand sat on it for minutes. Pull one number out on the box instead, and cap the call.
CTX=$(box "curl -s -m 5 http://127.0.0.1:8083/props | python3 -c 'import json,sys; print(json.load(sys.stdin)[\"default_generation_settings\"][\"n_ctx\"])' 2>/dev/null || echo 0" | tr -d '[:space:]' || echo 0)
if [ "${CTX:-0}" -gt 0 ] && [ "${CTX:-0}" -lt 12288 ] 2>/dev/null; then
    echo "внимание: на слот ${CTX:-0} токенов, окно из пяти фрагментов ~9.4k - строки упадут:" >&2
    echo "  colabx -a $ACC job kill serve-$TAG, потом запусти eval.sh ещё раз" >&2
fi

if [ "$ENV_URL" = "stub" ]; then
    # An answering stand never calls `/tool_call`: the stub refuses it loudly instead of pretending,
    # so a run that starts searching fails instead of scoring the stub.
    box "echo $TAG-stub-token > $BOX/.env.token" >/dev/null
    if box_up 9101; then
        echo "среда: stub уже на :9101"
    else
        jstart "$REPO/labs/colab/env_stub.py" env-stub || { echo "stub не запустился" >&2; exit 1; }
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
jstart "$(driver "stand-$NAME" bash "$BOX/labs/colab/stand.sh" \
    --rows "$BOX_ROWS" --out "$BOX_OUT" --shards "$SHARDS" --mode "$MODE" --limit "$LIMIT" \
    --env "$ENV_BOX" --token-file "$BOX/.env.token" --repo "$BOX" \
    ${TEMPERATURE:+--temperature "$TEMPERATURE"})" "stand-$NAME" \
    || { echo "job start упал" >&2; exit 1; }
colab job wait "stand-$NAME" --timeout "$WAIT" 2>&1 | tail -45

echo "== 5/5 результаты =="
colab get "$BOX_OUT" "$OUT_DIR/$NAME.jsonl" >/dev/null 2>&1 || echo "jsonl не забрал" >&2
colab get "$BOX_OUT.summary.json" "$OUT_DIR/$NAME.summary.json" >/dev/null 2>&1 || true
[ -f "$OUT_DIR/$NAME.summary.json" ] && cat "$OUT_DIR/$NAME.summary.json"
echo "локально: $OUT_DIR/$NAME.jsonl"
