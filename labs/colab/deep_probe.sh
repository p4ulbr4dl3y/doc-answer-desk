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
# The teacher's completions run to ~500 characters, and a 160-token cap cuts the call mid-JSON:
# the first probe read tool_parse_rate 0.861 at 160 and 1.0 at 400 on the same checkpoint, so the
# cap was measuring the budget, not the model.
MAX_NEW=${MAX_NEW:-400}
DATA=${DATA:-$HOME/.cache/ocrrag/sft/dataset/deep-v1.1}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2}
OUT=${OUT:-$HOME/.cache/ocrrag/eval/deep-probe.json}

cd "$(dirname "$0")/../.." || exit 1

[ -f "$DATA/val.jsonl" ] || { echo "нет $DATA/val.jsonl" >&2; exit 1; }

echo "== session"
timeout 900 colabx -a "$ACC" up --gpu T4 >/dev/null || exit 1

# The supervisor moves the trainer between accounts, so the free account of this morning is
# this afternoon's trainer: a probe that shared the card would halve its speed and could OOM it.
if timeout 120 colabx -a "$ACC" sh 'pgrep -f "lfm3_sft[.]py" >/dev/null && echo training || echo free' --timeout 100 2>/dev/null | grep -q training; then
    echo "на $ACC идёт обучение - возьми другой аккаунт (ACC=...)" >&2
    exit 1
fi

echo "== pack"
# lab-answer comes along: `deep_eval` imports the served refusal and citation rules from it,
# and a probe box has no workspace to install.
tar czf /tmp/labs-probe.tgz labs packages/lib-answer packages/core || exit 1
timeout 900 colabx -a "$ACC" put /tmp/labs-probe.tgz /content/labs-probe.tgz --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" sh 'mkdir -p /content/probe' --timeout 880 >/dev/null || exit 1
# The artifact repo is private, and a fresh runtime has no token: without this the pull reports
# "Repository Not Found" and the probe dies before it measures anything.
if [ -n "${HF_TOKEN:-}" ]; then
    printf '%s' "$HF_TOKEN" > /tmp/hf-token-probe
    timeout 900 colabx -a "$ACC" put /tmp/hf-token-probe /content/.hf_token --timeout 880 >/dev/null || exit 1
    rm -f /tmp/hf-token-probe
fi
timeout 900 colabx -a "$ACC" put "$DATA/val.jsonl" /content/probe/val.jsonl --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" sh 'cd /content && rm -rf labs packages && tar xzf labs-probe.tgz' --timeout 880 >/dev/null || exit 1

echo "== deps"
# The image ships torch for the card; transformers/peft are what a checkpoint needs to load.
# torchao goes: 0.10.0 is below what peft accepts and it fails the import of peft itself.
timeout 1800 colabx -a "$ACC" sh 'pip install -q -U "transformers>=4.57" peft accelerate jinja2; pip uninstall -y -q torchao' --timeout 1700 >/dev/null || exit 1

echo "== checkpoint"
timeout 1800 colabx -a "$ACC" sh "HF_TOKEN=\$(cat /content/.hf_token 2>/dev/null) python /content/labs/colab/pull_adapter.py --repo $HUB --step $STEP --out /content/adapter" --timeout 1700 >/dev/null || exit 1
resolved=$(timeout 300 colabx -a "$ACC" sh 'cat /content/adapter/STEP' --timeout 280 | uv run python -c 'import json,sys; print(json.load(sys.stdin).get("stdout","").strip())')
[ -n "$resolved" ] || { echo "не удалось определить чекпойнт" >&2; exit 1; }
echo "== checkpoint $resolved"

echo "== measure"
timeout 5400 colabx -a "$ACC" sh "cd /content/labs && PYTHONPATH=/content/packages/core/src:/content/packages/lib-answer/src python deep_eval.py \
    --model LiquidAI/LFM3-1.7B --adapter /content/adapter/checkpoint-$resolved \
    --rows /content/probe/val.jsonl --limit $LIMIT --generations $GENERATIONS \
    --max-new $MAX_NEW --max-prompt-tokens 4096 --temperature $TEMP --mode format --device cuda \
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
