#!/usr/bin/env bash
# One status line for the deep SFT run, and a verdict a timer can act on.
#
#   bash labs/colab/deep_pulse.sh; echo $?      # 0 ok, 2 needs a human, 1 no data
#
# Meant to be run every half hour from a timer. It reads the hub, so it answers after a session
# is gone; it reads the box only for liveness. The verdict is about *movement*: a trainer that is
# alive but has not written a metrics row in 25 minutes is stuck, not busy - and the process check
# in deep_loop.sh cannot tell those apart.
set -uo pipefail

ACC=${ACC:-oliver}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-deep-lora-v2}
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

state=$(timeout 150 uv run python - "$HUB" <<'PY'
import json
import pathlib
import sys
import time

from huggingface_hub import HfApi, hf_hub_download

repo = sys.argv[1]
api = HfApi()
files = api.list_repo_files(repo, repo_type="model")
steps = sorted({int(f.split("-")[1].split("/")[0]) for f in files if f.startswith("checkpoint-")})
total = None
try:
    run = json.loads(pathlib.Path(hf_hub_download(repo, "logs/run.json", repo_type="model")).read_text())
    total = ((run.get("steps") or {}).get("planned")) or None
except Exception:
    pass
rows = []
try:
    rows = [json.loads(line) for line in open(hf_hub_download(repo, "logs/metrics.jsonl", repo_type="model")) if line.strip()]
except Exception:
    pass
train = [r for r in rows if r.get("loss") is not None]
evals = [(r["step"], r["eval_loss"]) for r in rows if r.get("eval_loss") is not None]
last = train[-1] if train else {}
age = None
if last.get("step") is not None:
    age = last.get("_ts")
print(json.dumps({
    "checkpoints": steps,
    "step": last.get("step"),
    "loss": last.get("loss"),
    "grad": last.get("grad_norm"),
    "vram": last.get("peak_vram_gib"),
    "fallback": last.get("sdpa_fallback"),
    "evals": [[s, round(l, 4)] for s, l in evals[-3:]],
    "best": round(min(l for _, l in evals), 4) if evals else None,
    "total": total,
    "rows": len(rows),
}))
PY
) || { echo "pulse: hub unreachable"; exit 1; }

# The supervisor moves the run between accounts when a session dies, so a pulse pinned to one
# account answers "trainer is not running" about a training that is running on the next account.
# Ask each in turn, cheapest first, and keep the one that answers.
alive=0
stats=0
where=$ACC
for account in ${ACCOUNTS:-$ACC kathryn alt default extra jennifer pb personal}; do
    reply=$(timeout 120 colabx -a "$account" sh 'pgrep -f "lfm3_sft[.]py" >/dev/null && echo yes || echo no; stat -c %Y /content/runs/deep-sft/metrics.jsonl 2>/dev/null || echo 0' --timeout 100 2>/dev/null)
    [ -n "$reply" ] || continue
    parsed=$(printf '%s' "$reply" | uv run python -c '
import json, sys
data = json.load(sys.stdin)
lines = [line.strip() for line in str(data.get("stdout") or "").splitlines() if line.strip()]
print("1" if lines and lines[0] == "yes" else "0", lines[-1] if lines else "0")
' 2>/dev/null) || continue
    alive=$(printf '%s' "$parsed" | cut -d" " -f1)
    stats=$(printf '%s' "$parsed" | cut -d" " -f2)
    where=$account
    [ "$alive" = 1 ] && break
done

python3 - "$state" "$alive" "$stats" "$where" <<'PY'
import json
import sys
import time

state = json.loads(sys.argv[1])
alive = sys.argv[2].strip() in ("1", "yes", "2")
# `colabx sh` retries, so the mtime can arrive as "0\n0"; the last token is the answer.
raw = [part for part in (sys.argv[3] or "0").split() if part.lstrip("-").isdigit()]
mtime = int(raw[-1]) if raw else 0
steps = state.get("checkpoints") or []
last_eval = state.get("evals") or []
line = (
    f"[{sys.argv[4]}] step {state.get('step')}/{state.get('total') or '?'} loss {state.get('loss') if state.get('loss') is None else round(state['loss'], 3)} "
    f"|gn| {state.get('grad') if state.get('grad') is None else round(state['grad'], 2)} "
    f"vram {state.get('vram')} fallback {state.get('fallback')} "
    f"evals {last_eval} best {state.get('best')} ckpt {steps[-1] if steps else None}"
)
verdict = "ok"
if not state.get("rows"):
    verdict = "no data on the hub"
elif mtime and time.time() - mtime > 25 * 60:
    verdict = f"STALLED: no metrics row for {int((time.time() - mtime) / 60)} min"
elif not alive:
    verdict = "trainer is not running"
print(f"{line}\n  verdict: {verdict}")
sys.exit(0 if verdict == "ok" else 2)
PY
