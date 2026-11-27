#!/usr/bin/env bash
# One stand inside the rented box: split the rows, run K clients at once, merge, report.
#
# Why shards. One client sends one row at a time, so the card waits out every round trip and the
# decode of a ~90-token answer never fills a batch. `llama-server` runs with `--slots K` for the
# same reason, and the client is the only part of the rig that is still serial: K of them on K
# shards turn the same wall clock into two to three times the rows. The split is contiguous, not
# round robin, so merging the shards in order reproduces the row order of a single-client run and
# the two files can be diffed line by line.
#
# The rows must already be on the box, and so must the source (see labs/colab/eval.sh, which does
# both from the Mac). Run here for a rerun with different flags:
#
#   bash labs/colab/stand.sh --rows /content/data/plain-v9-trl/val.jsonl \
#       --out /content/runs/v9-val.jsonl --shards 4 --mode answer
#
# Flags, all optional but `--rows`/`--out`:
#   --shards N   how many clients (must match the server's `--slots`; 5 = 4 slots + one spare)
#   --mode       answer | search
#   --limit N    first N rows only (a smoke run, not a stand)
#   --temperature T  sampling temperature; unset means 0.0 (greedy). Best-of-N and RS need the
#                same rows answered several times, and a greedy run answers them the same way,
#                so the sampler's half of the experiment exists only at T > 0.
#   --endpoint   the model server; default :8083 inside the box
#   --env        the retrieval environment; for `--mode answer` the stub is enough
#   --token-file file holding the environment's token
set -uo pipefail

PY=${PY:-python}
REPO=${REPO:-/content}
LABS=${LABS:-$REPO/labs}
SHARDS=${SHARDS:-4}
MODE=${MODE:-answer}
LIMIT=${LIMIT:-0}
MAX_NEW=${MAX_NEW:-512}
TEMPERATURE=${TEMPERATURE:-}
ENDPOINT=${ENDPOINT:-http://127.0.0.1:8083}
ENV_URL=${ENV_URL:-http://127.0.0.1:9101}
TOKEN_FILE=${TOKEN_FILE:-$REPO/.env.token}
ROWS=""
OUT=""

while [ $# -gt 0 ]; do
    case "$1" in
        --rows) ROWS="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --shards) SHARDS="$2"; shift 2 ;;
        --mode) MODE="$2"; shift 2 ;;
        --limit) LIMIT="$2"; shift 2 ;;
        --max-new) MAX_NEW="$2"; shift 2 ;;
        --temperature) TEMPERATURE="$2"; shift 2 ;;
        --endpoint) ENDPOINT="$2"; shift 2 ;;
        --env) ENV_URL="$2"; shift 2 ;;
        --token-file) TOKEN_FILE="$2"; shift 2 ;;
        --repo) REPO="$2"; LABS="$REPO/labs"; shift 2 ;;
        *) echo "unknown flag: $1" >&2; exit 2 ;;
    esac
done

[ -n "$ROWS" ] || { echo "нет --rows" >&2; exit 2; }
[ -n "$OUT" ] || { echo "нет --out" >&2; exit 2; }
[ -f "$ROWS" ] || { echo "нет файла строк: $ROWS" >&2; exit 2; }
[ -f "$LABS/deep_rollout_eval.py" ] || { echo "нет исходников в $LABS: см. labs/colab/eval.sh" >&2; exit 2; }

# Fail on the import, not on the ninety-ninth row: a stand that dies at "the numbers" costs the
# whole run, and the fix (pip install -e packages/...) is one line.
if ! $PY -c "import ocrrag_plugin_answerer_agent, ocrrag_plugin_answerer_plain" 2>/dev/null; then
    echo "нет пакетов: $PY -m pip install -e $REPO/packages/core -e $REPO/packages/lib-answer \\" >&2
    echo "    -e $REPO/packages/lib-llm -e $REPO/packages/plugin-answerer-agent \\" >&2
    echo "    -e $REPO/packages/plugin-answerer-plain" >&2
    exit 2
fi

# The stand's own health check is the first row of every report; if the environment is not the
# one the rows were built against, the numbers describe a rig nobody deployed.
if ! curl -sf -m 10 "${ENV_URL%/}/health" >/dev/null; then
    echo "среда не отвечает: $ENV_URL/health (для --mode answer хватит labs/colab/env_stub.py)" >&2
    exit 2
fi
if ! curl -sf -m 10 "${ENDPOINT%/}/health" >/dev/null; then
    echo "модель не отвечает: $ENDPOINT/health (labs/colab/serve_gguf.py)" >&2
    exit 2
fi

WORK=$(mktemp -d /tmp/stand-XXXXXX)
[ "$SHARDS" -lt 1 ] && SHARDS=1

split_rows() {
    $PY - "$ROWS" "$WORK" "$SHARDS" "$LIMIT" <<'PY'
import json, pathlib, sys

rows, work, shards, limit = sys.argv[1], pathlib.Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
lines = [line for line in pathlib.Path(rows).read_text().splitlines() if line.strip()]
if limit:
    lines = lines[:limit]
# Contiguous shards: merging them in order gives back the file's order, so a sharded run and a
# single-client run differ by speed only.
size = (len(lines) + shards - 1) // shards
for index in range(shards):
    chunk = lines[index * size : (index + 1) * size]
    (work / f"rows-{index}.jsonl").write_text("".join(line + "\n" for line in chunk))
print(json.dumps({"rows": len(lines), "shards": shards, "size": size}))
PY
}

echo "stand: rows=$ROWS shards=$SHARDS mode=$MODE temperature=${TEMPERATURE:-0.0} endpoint=$ENDPOINT env=$ENV_URL"
echo "split: $(split_rows)"

started=$(date +%s)
pids=()
for index in $(seq 0 $((SHARDS - 1))); do
    $PY "$LABS/deep_rollout_eval.py" \
        --rows "$WORK/rows-$index.jsonl" \
        --mode "$MODE" \
        --endpoint "$ENDPOINT" \
        --url "$ENV_URL" \
        --token-file "$TOKEN_FILE" \
        --max-new "$MAX_NEW" \
        ${TEMPERATURE:+--temperature "$TEMPERATURE"} \
        --out "$WORK/out-$index.jsonl" \
        >"$WORK/log-$index.txt" 2>&1 &
    pids+=("$!")
done

failed=0
for index in $(seq 0 $((SHARDS - 1))); do
    if ! wait "${pids[$index]}"; then
        echo "shard $index упал:" >&2
        tail -5 "$WORK/log-$index.txt" >&2
        failed=1
    fi
done
elapsed=$(( $(date +%s) - started ))

mkdir -p "$(dirname "$OUT")"
# Explicit order, not a glob: `out-10` sorts before `out-2` in the shell, and a merged file whose
# rows are shuffled is a diff nobody can read.
: >"$OUT"
for index in $(seq 0 $((SHARDS - 1))); do
    [ -f "$WORK/out-$index.jsonl" ] && cat "$WORK/out-$index.jsonl" >>"$OUT"
done
lines=$(wc -l <"$OUT" | tr -d ' ')

$PY - "$OUT" "$MODE" "$elapsed" "$LABS" <<'PY'
import json, pathlib, sys

out, mode, elapsed, labs = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
sys.path.insert(0, labs)
from deep_rollout_eval import summarise  # noqa: E402

# `summarise` reports over the rows it is given: a merged file holding only the shards that
# finished would print a clean table for a partial run, so the count is compared with the split
# below and the exit code says which one happened.
rows = [json.loads(line) for line in pathlib.Path(out).read_text().splitlines() if line.strip()]
report = {"rows": len(rows), "seconds": elapsed,
          "s_per_row": round(elapsed / len(rows), 3) if rows else None,
          "summary": summarise(rows, mode)}
pathlib.Path(out + ".summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
print(json.dumps(report, ensure_ascii=False, indent=1))
PY

if [ "$failed" != 0 ]; then
    echo "НЕПОЛНЫЙ: часть шардов упала, файл $OUT неполон" >&2
    exit 1
fi
echo "готово: $OUT ($lines строк, ${elapsed} с)"
