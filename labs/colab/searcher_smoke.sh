#!/usr/bin/env bash
# Five rows per teacher path before the paid collection. The point is not dataset size:
# it is that the trace has the served system prompt, one tool call, a resolvable source and
# no transport error, on the same stand the full run will use.
set -uo pipefail

ROOT=${ROOT:-/content/ocrrag}
OUT=${OUT:-/content/searcher}
SMOKE="$OUT/smoke"
HF_REPO=${HF_REPO:-p4ulbr4dl3y/ocrrag-deep-env}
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
mkdir -p "$SMOKE"/{sets,traces,specs}

say() { echo "[$(date -u +%H:%M:%S)] $*"; }
questions="$OUT/input/searcher/refusals"
[ -s "$questions/all.jsonl" ] || { echo "нет $questions/all.jsonl"; exit 1; }

render_spec() {
  local trace="$1" spec="$2"
  "$PY" "$ROOT/labs/searcher_spec.py" --out "$spec" --trace "$trace" --dsn "$DSN" \
    --ns-table "$TABLE" >/dev/null || return 1
}

say "identity"
render_spec "$SMOKE/traces/fact-elsewhere.jsonl" "$SMOKE/specs/fact-elsewhere.yaml" || exit 1
ident=$("$PY" "$ROOT/labs/searcher_identity.py" --spec "$SMOKE/specs/fact-elsewhere.yaml") || exit 1
index_hash=$("$PY" -c 'import json,sys; print(json.loads(sys.argv[1])["index_hash"])' "$ident")
namespace=$("$PY" -c 'import json,sys; print(json.loads(sys.argv[1])["namespace"])' "$ident")
echo "$ident" | tee "$SMOKE/identity.json"
case "$namespace" in *"$SUFFIX") ;; *) echo "namespace mismatch"; exit 1;; esac

say "stop 5"
"$PY" "$ROOT/labs/searcher_stop_traces.py" \
  --questions "$questions/fact-in-window.jsonl" \
  --out "$SMOKE/traces/fact-in-window.jsonl" --limit 5 \
  --dsn "$DSN" --table "$TABLE" --ns "$SUFFIX" \
  --index-hash "$index_hash" --namespace "$namespace" --template "$TEMPLATE" \
  --search-k 6 || exit 1
"$PY" "$ROOT/labs/deep_search_rows.py" build \
  --out "$SMOKE/sets/fact-in-window" \
  --traces "$SMOKE/traces/fact-in-window.jsonl" \
  --questions "$questions/all.jsonl" --template "$TEMPLATE" || exit 1

say "fact-elsewhere 5"
render_spec "$SMOKE/traces/fact-elsewhere.jsonl" "$SMOKE/specs/fact-elsewhere.yaml" || exit 1
"$PY" "$ROOT/labs/deep_traces.py" deep-only \
  --spec "$SMOKE/specs/fact-elsewhere.yaml" \
  --trace "$SMOKE/traces/fact-elsewhere.jsonl" \
  --summary "$SMOKE/fact-elsewhere-summary.jsonl" \
  --provenance "$SMOKE/fact-elsewhere.provenance.json" \
  --rows "$questions/fact-elsewhere.jsonl" \
  --splits train,val,test --limit 5 --retries 1 || exit 1
"$PY" "$ROOT/labs/deep_search_rows.py" build \
  --out "$SMOKE/sets/fact-elsewhere" \
  --traces "$SMOKE/traces/fact-elsewhere.jsonl" \
  --questions "$questions/all.jsonl" --template "$TEMPLATE" || exit 1

say "corpus-empty 5"
render_spec "$SMOKE/traces/corpus-empty.jsonl" "$SMOKE/specs/corpus-empty.yaml" || exit 1
"$PY" "$ROOT/labs/deep_traces.py" fresh \
  --spec "$SMOKE/specs/corpus-empty.yaml" \
  --trace "$SMOKE/traces/corpus-empty.jsonl" \
  --summary "$SMOKE/corpus-empty-summary.jsonl" \
  --provenance "$SMOKE/corpus-empty.provenance.json" \
  --questions "$questions/corpus-empty.jsonl" \
  --splits train,val,test --limit 5 --concurrency 1 --retries 1 \
  --exclude-row-document || exit 1
"$PY" "$ROOT/labs/deep_search_rows.py" build \
  --out "$SMOKE/sets/corpus-empty" \
  --traces "$SMOKE/traces/corpus-empty.jsonl" \
  --questions "$questions/all.jsonl" --template "$TEMPLATE" || exit 1

say "shape audit"
"$PY" - <<'PY'
import json, pathlib
root = pathlib.Path("/content/searcher/smoke")
for name in ("fact-in-window", "fact-elsewhere", "corpus-empty"):
    report = json.loads((root / "sets" / name / "report.json").read_text())
    print(name, json.dumps({k: report.get(k) for k in
        ("rows", "variants", "buckets", "index_hashes", "templates", "tools_sha256", "search_k")},
        ensure_ascii=False))
    for split in ("train", "val", "test"):
        path = root / "sets" / name / f"{split}.jsonl"
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            calls = [c for m in row["completion"] for c in (m.get("tool_calls") or [])]
            if len(calls) != 1:
                raise SystemExit(f"{name}: {len(calls)} calls")
            print(" ", split, calls[0]["function"]["name"], calls[0]["function"]["arguments"])
PY

say "smoke done: $SMOKE"
