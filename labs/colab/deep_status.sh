#!/usr/bin/env bash
# What the deep SFT run is doing, from anywhere, whether or not a session still exists.
#
#   bash labs/colab/deep_status.sh            # session + job tail + the hub loss curve
#   ACC=alt bash labs/colab/deep_status.sh    # the account that holds the GPU
#
# Three sources, because each one dies differently: the session answers while the runtime lives,
# the job log lives as long as the session, and the hub outlives everything - `logs/metrics.jsonl`
# is pushed with every checkpoint precisely so this command works after a reclaim.
set -uo pipefail

ACC=${ACC:-kathryn}
RUN=${RUN:-deep-sft}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v1}
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

echo "== session ($ACC)"
timeout 90 colabx -a "$ACC" sh 'nvidia-smi --query-gpu=name,memory.used --format=csv,noheader' \
    --timeout 80 2>&1 | uv run python -c '
import json, sys
raw = sys.stdin.read().strip()
try:
    answer = json.loads(raw)
except json.JSONDecodeError:
    print("  no session or no answer:", raw[:120] or "empty")
    raise SystemExit
print("  ", (answer.get("stdout") or answer.get("error") or "no gpu line").strip())
'

echo "== job tail ($RUN)"
timeout 150 colabx -a "$ACC" sh "tr '\r' '\n' < /content/.colabx/jobs/$RUN/out.log | tail -12" \
    --timeout 140 2>&1 | uv run python -c '
import json, sys
raw = sys.stdin.read().strip()
try:
    answer = json.loads(raw)
except json.JSONDecodeError:
    print("  no job log:", raw[:120] or "empty")
    raise SystemExit
print(answer.get("stdout") or answer.get("error") or "  empty")
'

echo "== hub ($HUB)"
timeout 240 uv run python - "$HUB" <<'PY'
import sys

from huggingface_hub import HfApi, hf_hub_download

repo = sys.argv[1]
api = HfApi()
try:
    files = api.list_repo_files(repo, repo_type="model")
except Exception as exc:
    print("  no repo yet:", type(exc).__name__, "->", "nothing has been pushed")
    raise SystemExit
checkpoints = sorted(
    (name for name in files if name.startswith("checkpoint-") and name.endswith("adapter_model.safetensors")),
    key=lambda name: int(name.split("-")[1].split("/")[0]),
)
steps = [name.split("-")[1].split("/")[0] for name in checkpoints]
print("  checkpoints:", ", ".join(steps) or "none")
try:
    path = hf_hub_download(repo, "logs/metrics.jsonl", repo_type="model")
except Exception:
    print("  loss curve: not pushed yet")
    raise SystemExit
lines = [line for line in open(path) if line.strip()]
print(f"  loss curve: {len(lines)} rows")
for line in lines[-6:]:
    print("   ", line.strip()[:200])
losses = []
for line in lines:
    import json

    row = json.loads(line)
    if row.get("eval_loss") is not None:
        losses.append((row["step"], row["eval_loss"]))
if losses:
    best = min(losses, key=lambda pair: pair[1])
    print(f"  best eval_loss {best[1]:.4f} at step {best[0]} (of {len(losses)} evals)")
PY
