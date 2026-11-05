#!/usr/bin/env bash
# Measure one checkpoint on a free T4 with the format gate, without touching the trainer's box.
#
#   bash labs/colab/deep_probe.sh                    # newest checkpoint, 9 prompts x 4 samples
#   STEP=100 bash labs/colab/deep_probe.sh           # a specific checkpoint
#   ACC=extra LIMIT=12 bash labs/colab/deep_probe.sh
#
# Why a second box: the Mac's Metal path goes through the math fallback for GQA, so a 2k-token
# prefilled group runs at ~4 tokens/s and a 16k prompt asks for 17 GiB. A T4 has the efficient
# kernel, and the probe costs the extra account nothing - it is idle while the trainer runs on
# another account. The gate is shape agreement with the teacher (a search where the teacher
# searched, a citation where it cited, a refusal where it refused), because the served reward
# pays *any* refusal 1.0 and cannot tell "declined with the tool in hand" from a real answer
# miss - the v1 dataset's own defect read 0.868 mean reward while refusing 32 of 36 samples.
set -uo pipefail

ACC=${ACC:-extra}
STEP=${STEP:-0}
LIMIT=${LIMIT:-9}
GENERATIONS=${GENERATIONS:-4}
TEMP=${TEMP:-1.0}
DATA=${DATA:-$HOME/.cache/ocrrag/sft/dataset/deep-v1.1}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2}
OUT=${OUT:-$HOME/.cache/ocrrag/eval/deep-probe.json}

cd "$(dirname "$0")/../.." || exit 1

[ -f "$DATA/val.jsonl" ] || { echo "нет $DATA/val.jsonl" >&2; exit 1; }

echo "== session"
timeout 900 colabx -a "$ACC" up --gpu T4 >/dev/null || exit 1

echo "== pack"
tar czf /tmp/labs-probe.tgz labs || exit 1
timeout 900 colabx -a "$ACC" put /tmp/labs-probe.tgz /content/labs-probe.tgz --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" sh 'mkdir -p /content/probe' --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" put "$DATA/val.jsonl" /content/probe/val.jsonl --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" sh 'cd /content && rm -rf labs && tar xzf labs-probe.tgz' --timeout 880 >/dev/null || exit 1

echo "== deps"
# The image ships torch for the card; transformers/peft are what a checkpoint needs to load.
timeout 1800 colabx -a "$ACC" sh 'pip install -q -U "transformers>=4.57" peft accelerate jinja2' --timeout 1700 >/dev/null || exit 1

echo "== checkpoint"
timeout 1800 colabx -a "$ACC" sh "STEP=$STEP HUB=$HUB HF_TOKEN=\$(cat /content/.hf_token 2>/dev/null || echo \$HF_TOKEN) python - <<'PY'
import os, sys
from huggingface_hub import HfApi, snapshot_download
api = HfApi()
repo = os.environ['HUB']
step = int(os.environ['STEP'])
names = api.list_repo_files(repo, repo_type='model')
steps = sorted({int(f.split('-')[1].split('/')[0]) for f in names if f.startswith('checkpoint-')})
if not steps:
    sys.exit('на хабе нет чекпойнтов: ' + repo)
step = step if step in steps else steps[-1]
snapshot_download(repo, local_dir='/content/adapter', allow_patterns=[f'checkpoint-{step}/*'])
open('/content/adapter/STEP', 'w').write(str(step))
print('adapter', step)
" --timeout 1700 >/dev/null || exit 1
resolved=$(timeout 300 colabx -a "$ACC" sh 'cat /content/adapter/STEP' --timeout 280 | uv run python -c 'import json,sys; print(json.load(sys.stdin).get("stdout","").strip())')
echo "== checkpoint $resolved"

echo "== measure"
timeout 5400 colabx -a "$ACC" sh "cd /content/labs && python deep_eval.py \
    --model LiquidAI/LFM3-1.7B --adapter /content/adapter/checkpoint-$resolved \
    --rows /content/probe/val.jsonl --limit $LIMIT --generations $GENERATIONS \
    --max-new 160 --max-prompt-tokens 4096 --temperature $TEMP --mode format --device cuda \
    --out /content/probe/report.json" --timeout 5300 >/dev/null || exit 1

timeout 600 colabx -a "$ACC" get /content/probe/report.json "$OUT" --timeout 580 >/dev/null || exit 1
uv run python - "$OUT" <<'PY'
import json
import sys

report = json.load(open(sys.argv[1]))
for key, value in report.items():
    if key != "examples":
        print(f"{key} = {value}")
PY
