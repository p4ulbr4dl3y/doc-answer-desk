#!/usr/bin/env bash
# run_colab_orpo.sh — One-command ORPO training for Qwen3-1.7B on Google Colab T4 GPU
set -euo pipefail

SESSION="${1:-rag}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATASET="${REPO_ROOT}/labs/orpo/data/orpo_pairs.jsonl"
SCRIPT="${REPO_ROOT}/labs/orpo/train_orpo_qwen3.py"
HF_TOKEN="${HF_TOKEN:-$(python3 -c "import os; [print(l.split('=',1)[1].strip('\"\'\n')) for l in open(os.path.expanduser('~/.zshrc')) if 'export HF_TOKEN=' in l]")}"
HUB_REPO="p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA"

echo "=== ORPO Qwen3-1.7B Colab Automation ==="
echo "Session: ${SESSION}"
echo "HuggingFace Hub Repo: ${HUB_REPO}"

# 1. Verify dataset exists
if [[ ! -f "${DATASET}" ]]; then
    echo "Dataset not found. Generating preference pairs..."
    uv run python "${REPO_ROOT}/labs/orpo/prepare_pairs.py"
fi

# 2. Check / Claim Colab session with T4 GPU
echo "Checking Colab session ${SESSION}..."
if ! colab status -s "${SESSION}" 2>/dev/null; then
    echo "Provisioning / claiming T4 GPU session '${SESSION}'..."
    colab claim --gpu T4 -s "${SESSION}" || colab new -s "${SESSION}" --gpu T4 --keepalive
fi

# 3. Setup remote environment (Unsloth + TRL)
echo "Installing Unsloth and TRL on remote runtime..."
echo '!pip install -q unsloth "trl>=0.8.6" peft accelerate bitsandbytes' | colab exec -s "${SESSION}"

# 4. Upload dataset and training script
echo "Uploading training script and dataset..."
colab upload -s "${SESSION}" "${SCRIPT}" /content/train_orpo_qwen3.py
echo '!mkdir -p /content/labs/orpo/data /content/models/exported-orpo' | colab exec -s "${SESSION}"
colab upload -s "${SESSION}" "${DATASET}" /content/labs/orpo/data/orpo_pairs.jsonl

# 5. Run training and push LoRA adapter to HF Hub
echo "Starting preference training on remote T4 GPU (estimated: 7-10 minutes)..."
echo "!python /content/train_orpo_qwen3.py --data /content/labs/orpo/data/orpo_pairs.jsonl --out-dir /content/outputs/qwen3-dpo-lora --hub-repo ${HUB_REPO}" | colab exec -s "${SESSION}" --env "HF_TOKEN=${HF_TOKEN}" --timeout 1800

echo "=== Training and LoRA adapter upload to HuggingFace Hub finished! ==="
