#!/bin/bash
# Put the production serving rig back on this machine from the hubs.
#
# Why this exists: the Mac is not storage. Everything that is not served is published, and this script
# is the proof that deleting it costs a download rather than a rebuild.
#
# What counts as production here, and therefore what stays on disk:
#   - the embedder and the reranker, because `labs/metal_rig.sh` serves them on :8098 and :8090;
#   - the answerer quants of the version that was scored - Q8_0 for Metal, Q4_K_M for the CPU
#     customer. The scored version is v9 (`docs/experiments/2026-11-09-plain-v9-sft.md`); v7 stays
#     on the hub, so a rollback is `TAG=v7 bash labs/fetch_prod.sh`.
#
#   bash labs/fetch_prod.sh            # only what is missing
#   bash labs/fetch_prod.sh --force    # re-download everything
#   TAG=v7 bash labs/fetch_prod.sh     # roll the answerer back
#
# Exit codes: 0 the rig is complete, 1 something is missing after the attempt.
set -u
cd "$(dirname "$0")/.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

FORCE=${1:-}
TAG=${TAG:-v9}
MODELS=$HOME/.cache/ocrrag/stack/models
QUANTS=$HOME/.cache/ocrrag/lfm3/$TAG-gguf
mkdir -p "$MODELS" "$QUANTS"
say() { echo "$*"; }
missing() { [ "$FORCE" = "--force" ] || [ ! -s "$1" ]; }

get() { # repo, file, dest
  local dest=$3
  if missing "$dest"; then
    say "тяну $2 из $1"
    timeout 3600 uv run python - "$1" "$2" "$dest" <<'PY' || return 1
import shutil, sys
from huggingface_hub import hf_hub_download
repo, name, dest = sys.argv[1:4]
src = hf_hub_download(repo, name, repo_type="model")
shutil.copy(src, dest)
PY
  else
    say "есть $dest"
  fi
}

get p4ulbr4dl3y/giga-embeddings-instruct-480M-0826-GGUF \
    giga-embeddings-480m-0826-q8_0.gguf "$MODELS/giga-embeddings-480m-0826-q8_0.gguf"
get p4ulbr4dl3y/ru-reranker-edge-150m-GGUF edge150m-Q8_0.gguf "$MODELS/edge150m-Q8_0.gguf"
get p4ulbr4dl3y/ocrrag-lfm3-plain-gguf-$TAG LFM3-1.7B-plain-Q8_0.gguf \
    "$QUANTS/LFM3-1.7B-plain-Q8_0.gguf"
get p4ulbr4dl3y/ocrrag-lfm3-plain-gguf-$TAG LFM3-1.7B-plain-Q4_K_M.gguf \
    "$QUANTS/LFM3-1.7B-plain-Q4_K_M.gguf"

rc=0
for f in "$MODELS/giga-embeddings-480m-0826-q8_0.gguf" "$MODELS/edge150m-Q8_0.gguf" \
         "$QUANTS/LFM3-1.7B-plain-Q8_0.gguf" "$QUANTS/LFM3-1.7B-plain-Q4_K_M.gguf"; do
  if [ -s "$f" ]; then
    awk -v n="$(basename "$f")" -v b="$(wc -c <"$f")" 'BEGIN{printf "%s %.2f GiB\n", n, b/1073741824}'
  else
    say "НЕТ $f"; rc=1
  fi
done
say "стенд: bash labs/metal_rig.sh up   (embedder :8098, reranker :8090)"
exit "$rc"
