#!/usr/bin/env bash
# run_colab_orpo.sh — One-command ORPO training for Qwen3-1.7B on Google Colab T4 GPU
set -euo pipefail

SESSION="${1:-rag}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATASET="${REPO_ROOT}/labs/orpo/data/orpo_pairs.jsonl"
SCRIPT="${REPO_ROOT}/labs/orpo/train_orpo_qwen3.py"
HF_TOKEN="${HF_TOKEN:-$(grep -E '^export HF_TOKEN=' ~/.zshrc 2>/dev/null | head -n1 | cut -d'=' -f2 | tr -d '\"'\'')}"
HUB_REPO="p4ulbr4dl3y/Qwen3-1.7B-ORPO-GGUF"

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

# 5. Run training and GGUF export (with extended timeout)
echo "Starting ORPO training on remote T4 GPU (estimated: 12-15 minutes)..."
echo "!python /content/train_orpo_qwen3.py --data /content/labs/orpo/data/orpo_pairs.jsonl --export-dir /content/models/exported-orpo --hub-repo ${HUB_REPO}" | colab exec -s "${SESSION}" --env "HF_TOKEN=${HF_TOKEN}" --timeout 1800

# 6. Download the resulting GGUF model
echo "Downloading exported GGUF model to local repo..."
mkdir -p "${REPO_ROOT}/models/gguf"
colab download -s "${SESSION}" /content/models/exported-orpo/Qwen3-1.7B-ORPO-Q4_K_M.gguf "${REPO_ROOT}/models/gguf/Qwen3-1.7B-ORPO-Q4_K_M.gguf" || true

echo "=== Training and GGUF export finished! ==="
