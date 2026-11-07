#!/usr/bin/env bash
# Fetch the rest of the searcher stand from the hub, then build postgres and the venv.
#
# The code itself arrives first, as `searcher/code.tgz`: this file is inside that archive, so it
# cannot download itself. Everything else - the merged plain refusals, the v2 dump and both
# ggufs - comes from the same private dataset through `hf_hub_download`. No file is pushed from
# the laptop: the home uplink is the slowest link in this pipeline.
set -euo pipefail

ROOT=${ROOT:-/content/ocrrag}
ART=${ART:-/content/artefacts}
REPO=${HF_REPO:-p4ulbr4dl3y/ocrrag-deep-env}
TOKEN_FILE=${HF_TOKEN_FILE:-/content/.hf_token}
export HF_TOKEN=$(cat "$TOKEN_FILE")
mkdir -p "$ART" /content/searcher/input /content/logs

echo "[fetch] input + dump + gguf"
PYTHON=${ROOT}/.venv/bin/python
[ -x "$PYTHON" ] || PYTHON=python3
"$PYTHON" - <<PY
import os
from huggingface_hub import snapshot_download
snapshot_download(
    repo_id="${REPO}",
    repo_type="dataset",
    local_dir="${ART}",
    allow_patterns=["searcher/input.tgz", "v2/v2-metal.sql.gz", "gguf/**"],
    token=os.environ["HF_TOKEN"],
)
PY

tar xzf "$ART/searcher/input.tgz" -C /content/searcher/input

echo "[fetch] reassemble the embedder"
EMB="$ART/gguf/giga-embeddings-480m-0826-q8_0.gguf"
if [ ! -s "$EMB" ]; then
  cat "$ART"/gguf/parts/emb-part-* > "$EMB"
fi
ls -lh "$ART"/gguf/giga-embeddings-480m-0826-q8_0.gguf "$ART"/gguf/edge150m-Q8_0.gguf

echo "[fetch] setup"
SQL="$ART/v2/v2-metal.sql.gz" bash "$ROOT/labs/colab/searcher_setup.sh"
