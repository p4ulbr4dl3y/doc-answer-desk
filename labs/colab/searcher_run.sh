#!/usr/bin/env bash
# Collect the three searcher buckets on the Colab stand, then cut three sets and merge them.
#
# The teacher is the served deep answerer, not a script: `deep-only` drives the escalation turn
# for fact-elsewhere, `fresh` drives a question-only turn for a world with the source document
# removed. The stop family is deterministic and costs no tokens: the window already holds the
# source, so the only correct move is `finish_search(found=true)`.
set -uo pipefail

ROOT=${ROOT:-/content/ocrrag}
OUT=${OUT:-/content/searcher}
HF_REPO=${HF_REPO:-p4ulbr4dl3y/ocrrag-deep-env}
HF_TOKEN_FILE=${HF_TOKEN_FILE:-/content/.hf_token}
DSN=${OCRRAG_DSN:-postgresql://yegor@127.0.0.1:5432/ocrrag}
TABLE=${OCRRAG_NS_TABLE:-metal_chunks}
SUFFIX=${OCRRAG_NS_SUFFIX:-ba85939c}
TEMPLATE="$ROOT/labs/searcher_spec.tmpl.yaml"
PY="$ROOT/.venv/bin/python"
export PYTHONPATH="$ROOT/labs"
export OCRRAG_DSN="$DSN"
export OCRRAG_NS_TABLE="$TABLE"
export OCRRAG_NS_SUFFIX="$SUFFIX"
export OCRRAG_AUTH=${OCRRAG_AUTH:-/content/auth.json}
export DEEP_TRACE_TEMPLATE="$TEMPLATE"
export HF_TOKEN=$(cat "$HF_TOKEN_FILE" 2>/dev/null || true)

mkdir -p "$OUT"/{sets,traces,specs,logs}
say() { echo "[$(date -u +%H:%M:%S)] $*"; }

questions="$OUT/input/searcher/refusals"
if [ ! -s "$questions/all.jsonl" ]; then
  say "input from HF"
  HF_TOKEN="$HF_TOKEN" "$PY" - <<PY
import os, tarfile
from huggingface_hub import hf_hub_download
path = hf_hub_download(repo_id="${HF_REPO}", filename="searcher/input.tgz",
                       repo_type="dataset", token=os.environ["HF_TOKEN"],
                       local_dir="/content/artefacts")
with tarfile.open(path) as tar:
    tar.extractall("/content/searcher/input")
PY
  questions="$OUT/input/searcher/refusals"
fi
[ -s "$questions/all.jsonl" ] || { echo "нет all.jsonl"; exit 1; }

render_spec() {
  local trace="$1" spec="$2"
  "$PY" "$ROOT/labs/searcher_spec.py" --out "$spec" --trace "$trace" --dsn "$DSN" \
    --ns-table "$TABLE" >/dev/null || return 1
}

say "identity"
render_spec "$OUT/traces/fact-elsewhere.jsonl" "$OUT/specs/fact-elsewhere.yaml" || exit 1
ident=$("$PY" "$ROOT/labs/searcher_identity.py" --spec "$OUT/specs/fact-elsewhere.yaml") || exit 1
index_hash=$("$PY" -c 'import json,sys; print(json.loads(sys.argv[1])["index_hash"])' "$ident")
namespace=$("$PY" -c 'import json,sys; print(json.loads(sys.argv[1])["namespace"])' "$ident")
echo "$ident" | tee "$OUT/identity.json"
case "$namespace" in
  *"$SUFFIX") ;;
  *) echo "namespace не содержит $SUFFIX: $namespace"; exit 1 ;;
esac

if [ ! -s "$OUT/sets/fact-in-window/report.json" ]; then
  say "stop traces"
  "$PY" "$ROOT/labs/searcher_stop_traces.py" \
    --questions "$questions/fact-in-window.jsonl" \
    --out "$OUT/traces/fact-in-window.jsonl" \
    --dsn "$DSN" --table "$TABLE" --ns "$SUFFIX" \
    --index-hash "$index_hash" --namespace "$namespace" --template "$TEMPLATE" \
    --search-k 6 || exit 1
  say "stop set"
  "$PY" "$ROOT/labs/deep_search_rows.py" build \
    --out "$OUT/sets/fact-in-window" \
    --traces "$OUT/traces/fact-in-window.jsonl" \
    --questions "$questions/all.jsonl" --template "$TEMPLATE" || exit 1
fi

if [ ! -s "$OUT/sets/fact-elsewhere/report.json" ]; then
  say "fact-elsewhere teacher (508)"
  render_spec "$OUT/traces/fact-elsewhere.jsonl" "$OUT/specs/fact-elsewhere.yaml" || exit 1
  "$PY" "$ROOT/labs/deep_traces.py" deep-only \
    --spec "$OUT/specs/fact-elsewhere.yaml" \
    --trace "$OUT/traces/fact-elsewhere.jsonl" \
    --summary "$OUT/logs/fact-elsewhere-summary.jsonl" \
    --provenance "$OUT/logs/fact-elsewhere.provenance.json" \
    --rows "$questions/fact-elsewhere.jsonl" \
    --splits train,val,test --shard 0 --concurrency 8 --retries 3 || exit 1
  say "fact-elsewhere set"
  "$PY" "$ROOT/labs/deep_search_rows.py" build \
    --out "$OUT/sets/fact-elsewhere" \
    --traces "$OUT/traces/fact-elsewhere.jsonl" \
    --questions "$questions/all.jsonl" --template "$TEMPLATE" || exit 1
fi

if [ ! -s "$OUT/sets/corpus-empty/report.json" ]; then
  say "corpus-empty teacher (135)"
  render_spec "$OUT/traces/corpus-empty.jsonl" "$OUT/specs/corpus-empty.yaml" || exit 1
  "$PY" "$ROOT/labs/deep_traces.py" fresh \
    --spec "$OUT/specs/corpus-empty.yaml" \
    --trace "$OUT/traces/corpus-empty.jsonl" \
    --summary "$OUT/logs/corpus-empty-summary.jsonl" \
    --provenance "$OUT/logs/corpus-empty.provenance.json" \
    --questions "$questions/corpus-empty.jsonl" \
    --splits train,val,test --shard 0 --concurrency 4 --retries 3 \
    --exclude-row-document || exit 1
  say "corpus-empty set"
  "$PY" "$ROOT/labs/deep_search_rows.py" build \
    --out "$OUT/sets/corpus-empty" \
    --traces "$OUT/traces/corpus-empty.jsonl" \
    --questions "$questions/all.jsonl" --template "$TEMPLATE" || exit 1
fi

say "merge behind five gates"
"$PY" "$ROOT/labs/merge_searcher_sets.py" \
  --set "$OUT/sets/fact-in-window" \
  --set "$OUT/sets/fact-elsewhere" \
  --set "$OUT/sets/corpus-empty" \
  --out "$OUT/merged" >"$OUT/logs/merge.json" || exit 1
cat "$OUT/logs/merge.json"

say "split val >= 15%"
"$PY" "$ROOT/labs/searcher_balance.py" --dir "$OUT/merged" --val-share 0.15 \
  >"$OUT/merged/balance.json" || exit 1
cp "$OUT/merged/balance.json" "$OUT/logs/balance.json"
cat "$OUT/merged/balance.json"

say "preflight"
"$PY" "$ROOT/labs/deep_preflight.py" --dir "$OUT/merged" --shape search --window 25856 \
  >"$OUT/logs/preflight.log" 2>&1 || {
    tail -80 "$OUT/logs/preflight.log"; exit 1;
  }
tail -60 "$OUT/logs/preflight.log"
say "done: $OUT/merged"
