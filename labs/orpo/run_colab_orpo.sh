#!/usr/bin/env bash
# run_colab_orpo.sh — One-command ORPO training for Qwen3-1.7B on Google Colab T4 GPU
set -euo pipefail

SESSION="${1:-orpo-qwen3}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATASET="${REPO_ROOT}/labs/orpo/data/orpo_pairs.jsonl"
SCRIPT="${REPO_ROOT}/labs/orpo/train_orpo_qwen3.py"

echo "=== ORPO Qwen3-1.7B Colab Automation ==="
echo "Session: ${SESSION}"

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
echo "Uploading training scripts and dataset to /content/labs/orpo..."
echo '!mkdir -p /content/labs/orpo/data /content/models/exported-orpo' | colab exec -s "${SESSION}"
colab exec -s "${SESSION}" -f "${SCRIPT}" < /dev/null || true

# Direct upload via python snippet in colab exec
python3 -c "
import subprocess, sys
session = '${SESSION}'
data_file = '${DATASET}'
print('Streaming dataset to Colab session...')
with open(data_file, 'rb') as f:
    content = f.read().decode('utf-8')
# Write remote file
code = f'''with open('/content/labs/orpo/data/orpo_pairs.jsonl', 'w', encoding='utf-8') as f:
    f.write({repr(content)})
print('Dataset uploaded successfully to /content/labs/orpo/data/orpo_pairs.jsonl')
'''
proc = subprocess.run(['colab', 'exec', '-s', session], input=code.encode('utf-8'), capture_output=True, text=True)
print(proc.stdout)
if proc.returncode != 0:
    print(proc.stderr, file=sys.stderr)
"

# 5. Run training and GGUF export
echo "Starting ORPO training on remote T4 GPU..."
echo '!python /content/train_orpo_qwen3.py --data /content/labs/orpo/data/orpo_pairs.jsonl --export-dir /content/models/exported-orpo' | colab exec -s "${SESSION}"

echo "=== Training and GGUF export finished! ==="
