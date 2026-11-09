#!/usr/bin/env bash
# The retrieval stand's artefacts on the box: embedder, reranker, and the eval_chunks dump.
#
# Why this is a file and not one more string inside `deep_env.sh`: the `snapshot_download` call
# needs three levels of quoting at once (bash single quotes around the step, python double quotes
# around its arguments, the repo id as a shell variable), and the string version lost the repo id's
# own quotes on the way through. The job then died with `NameError: name 'p4ulbr4dl3y' is not
# defined`, the last `ls` failed, and the stand was left without a corpus.
#
# The artefacts come from the hub, not from the supervising machine: the home uplink pushes 600 MB
# in two minutes, while the LAN between the Mac and the serving box measured 23 KB/s - six hours for
# one gguf, which is how a "quick" transfer eats a night.
set -uo pipefail

ARTEFACTS=${ARTEFACTS:-p4ulbr4dl3y/ocrrag-deep-env}
export ARTEFACTS
export HF_TOKEN
HF_TOKEN=$(cat /content/.hf_token 2>/dev/null)

pip install -q huggingface_hub >/dev/null 2>&1 || { echo "нет huggingface_hub" >&2; exit 1; }
python - <<'PY' || exit 1
import os

from huggingface_hub import snapshot_download

snapshot_download(
    os.environ["ARTEFACTS"],
    repo_type="dataset",
    allow_patterns=["gguf/*", "pg/*"],
    local_dir="/content/artefacts",
)
PY

# The embedder leaves the serving box as ten parts: one 520 MB PUT died with `SSL: UNEXPECTED_EOF`
# there, while ten 52 MB PUTs landed in a minute. Reassembly is a `cat` and a size.
cd /content/artefacts/gguf || { echo "нет /content/artefacts/gguf" >&2; exit 1; }
[ -f giga-embeddings-480m-0826-q8_0.gguf ] || cat parts/emb-part-* >giga-embeddings-480m-0826-q8_0.gguf
stat -c "%s %n" giga-embeddings-480m-0826-q8_0.gguf edge150m-Q8_0.gguf || exit 1
ls /content/artefacts/pg/eval_chunks.sql /content/artefacts/pg/eval_chunks.csv.gz >/dev/null || {
    echo "нет дампа eval_chunks" >&2
    exit 1
}
