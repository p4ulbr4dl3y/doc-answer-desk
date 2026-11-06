#!/usr/bin/env bash
# GRPO on a card, in one command: adapter from the hub, a seeded trainer, a timed pilot.
#
#   URL=https://xxx.trycloudflare.com bash labs/colab/deep_grpo.sh
#   ACC=kathryn STEP=120 STEPS=40 bash labs/colab/deep_grpo.sh
#
# Why a pilot before a run: a GRPO step is not a smaller SFT step. It samples `generations`
# completions per prompt, every completion that is a tool call costs a live search, and the
# reward is spent on those searches whether the policy learns anything or not. A night is the
# wrong unit for finding out that the environment is unreachable, that the reward is flat, or
# that a step takes four minutes; forty steps are the right unit, and the gates decide.
#
# The environment is not started here. Two shapes work and both are a URL:
#   - firebat behind NAT, bridged: `cloudflared tunnel --url http://127.0.0.1:9101` on the Mac,
#     the tunnel's own address goes into URL (about 20 s per search);
#   - the same env server on this card with the corpus from a file (about 1-2 s per search) -
#     that is the shape the corpus export and the parity gate exist for.
set -uo pipefail

ACC=${ACC:-kathryn}
STEP=${STEP:-0}
STEPS=${STEPS:-40}
ROWS=${ROWS:-2}
GENERATIONS=${GENERATIONS:-4}
MAX_NEW=${MAX_NEW:-256}
LR=${LR:-1e-6}
URL=${URL:-}
TOKEN_FILE=${TOKEN_FILE:-$HOME/.cache/ocrrag/deep-trace/env.token}
DATA=${DATA:-$HOME/.cache/ocrrag/sft/dataset/deep-v1.1}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2}

HERE=$(cd "$(dirname "$0")" && pwd)
cd "$HERE/../.." || exit 1
# `lib.sh`: long steps run detached, so the local side does not pin a core while the card works.
. "$HERE/lib.sh"

[ -f "$DATA/train.jsonl" ] || { echo "нет $DATA/train.jsonl" >&2; exit 1; }
[ -n "$URL" ] || { echo "нужен URL среды (мост к firebat или локальный env-сервер)" >&2; exit 1; }
[ -f "$TOKEN_FILE" ] || { echo "нет токена среды $TOKEN_FILE" >&2; exit 1; }

echo "== session"
timeout 900 colabx -a "$ACC" up --gpu T4 >/dev/null || exit 1

if timeout 120 colabx -a "$ACC" sh 'pgrep -f "lfm3_sft[.]py" >/dev/null && echo training || echo free' --timeout 100 2>/dev/null | grep -q training; then
    echo "на $ACC идёт обучение - возьми другой аккаунт (ACC=...)" >&2
    exit 1
fi

echo "== pack"
tar czf /tmp/labs-grpo.tgz labs packages/lib-answer packages/core || exit 1
timeout 900 colabx -a "$ACC" put /tmp/labs-grpo.tgz /content/labs-grpo.tgz --timeout 880 >/dev/null || exit 1
if [ -n "${HF_TOKEN:-}" ]; then
    printf '%s' "$HF_TOKEN" > /tmp/hf-token-grpo
    timeout 900 colabx -a "$ACC" put /tmp/hf-token-grpo /content/.hf_token --timeout 880 >/dev/null || exit 1
    rm -f /tmp/hf-token-grpo
fi
timeout 900 colabx -a "$ACC" sh 'mkdir -p /content/deep-data' --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" put "$DATA/train.jsonl" /content/deep-data/train.jsonl --timeout 880 >/dev/null || exit 1
timeout 900 colabx -a "$ACC" put "$TOKEN_FILE" /content/env.token --timeout 880 >/dev/null || exit 1
# Extract over, never `rm -rf packages`: when the stand lives on this card, those directories are
# what the env server imports from and what the editable installs point at. A wipe leaves the
# trainer running against a half-deleted tree and the stand dead on its next restart.
timeout 900 colabx -a "$ACC" sh 'cd /content && tar xzf labs-grpo.tgz' --timeout 880 >/dev/null || exit 1

echo "== deps"
# trl is pinned: the GRPO trainer's arguments are the version's arguments, and 1.17.1 is the one
# the smoke ran on. torchao 0.10.0 breaks peft's import on this image and is removed.
tmp=$(mktemp)
cat > "$tmp" <<'CMD'
pip install -q "trl==1.17.1" "transformers>=4.57" peft accelerate
pip uninstall -y -q torchao || true
CMD
detach deps "$tmp" 1800 || exit 1
rc=$(await_job deps 20)
rm -f "$tmp"
[ "$rc" = 0 ] || { echo "зависимости не встали ($rc)" >&2; exit 1; }

echo "== checkpoint"
tmp=$(mktemp)
printf 'HF_TOKEN=$(cat /content/.hf_token 2>/dev/null) python /content/labs/colab/pull_adapter.py --repo %s --step %s --out /content/adapter\n' "$HUB" "$STEP" > "$tmp"
detach pull "$tmp" 1800 || exit 1
rc=$(await_job pull 20)
rm -f "$tmp"
[ "$rc" = 0 ] || { echo "чекпойнт не скачался ($rc)" >&2; exit 1; }
resolved=$(timeout 300 colabx -a "$ACC" sh 'cat /content/adapter/STEP' --timeout 280 | uv run python -c 'import json,sys; print(json.load(sys.stdin).get("stdout","").strip())')
[ -n "$resolved" ] || { echo "не удалось определить чекпойнт" >&2; exit 1; }
echo "== adapter checkpoint $resolved"

echo "== pilot $STEPS steps, rows=$ROWS generations=$GENERATIONS"
started=$(date +%s)
tmp=$(mktemp)
cat > "$tmp" <<CMD
cd /content/labs
export PYTHONPATH=/content/packages/core/src:/content/packages/lib-answer/src
python deep_grpo_train.py \
    --model LiquidAI/LFM3-1.7B --adapter /content/adapter/checkpoint-$resolved \
    --data /content/deep-data/train.jsonl --out /content/runs/grpo-pilot \
    --steps $STEPS --rows $ROWS --generations $GENERATIONS --max-new $MAX_NEW --lr $LR \
    --max-prompt-tokens 4096 --url $URL --token-file /content/env.token --save-steps 20
CMD
detach pilot "$tmp" 14400 || exit 1
rc=$(await_job pilot 60)
rm -f "$tmp"
tail_job pilot 60
elapsed=$(( $(date +%s) - started ))

echo "== timing: ${elapsed}s wall for $STEPS steps, $((elapsed / STEPS))s per step"
[ $rc -eq 0 ] || { echo "пилот упал с кодом $rc" >&2; exit $rc; }
