#!/usr/bin/env bash
# Push the GRPO pilot into a fresh Kaggle kernel and wait for the verdict.
#
#   bash labs/kaggle/run.sh                      # 12 steps, 1 prompt, 8 generations
#   STEPS=24 GENERATIONS=16 bash labs/kaggle/run.sh
#   UNTIL=search bash labs/kaggle/run.sh         # only the stand, ~5 min, cheap gate
#
# Why a script and not a notebook: a Kaggle run is a batch session - it starts from an empty
# container, has no shell, and the only thing that survives is `/kaggle/working`. Everything the
# Colab flow did between `colabx sh` calls therefore has to be inside `deep_pilot.py`; this file
# is only the part that runs on the Mac.
#
# Kaggle has no environment variables either, so the parameters and the hub token are compiled
# into the kernel text here. That is why the token must come from a place that is not the repo,
# and why `kagglex` warns when the kernel carries one.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
cd "$ROOT" || exit 1

STEPS=${STEPS:-12}
ROWS=${ROWS:-1}
GENERATIONS=${GENERATIONS:-8}
MAX_NEW=${MAX_NEW:-256}
MAX_PROMPT=${MAX_PROMPT:-2048}
LR=${LR:-1e-6}
ADAPTER_STEP=${ADAPTER_STEP:-150}
CLEAN=${CLEAN:-}
TRAIN_CARD=${TRAIN_CARD:-1}
STAND_CARD=${STAND_CARD:-0}
UNTIL=${UNTIL:-all}
SKIP=${SKIP:-}
NAME=${NAME:-deep-pilot}
OUT=${OUT:-/tmp/kx-pilot}
# Each attempt gets its own directory: two runs sharing one out dir read each other's logs and
# reported the wrong stage as the last one.
RUN_DIR="$OUT/$NAME-$(date +%H%M%S)"
KERNEL_TIMEOUT=${KERNEL_TIMEOUT:-10800}
WAIT_TIMEOUT=${WAIT_TIMEOUT:-9000}

# Credentials live in the shell rc, not in the repo, and this shell is not interactive.
eval "$(rg '^export KAGGLE' "$HOME/.zshrc")"
eval "$(rg '^export HF' "$HOME/.zshrc")"
[ -n "${KAGGLE_API_TOKEN:-}" ] || { echo "нет KAGGLE_API_TOKEN в ~/.zshrc" >&2; exit 1; }
[ -n "${HF_TOKEN:-}" ] || { echo "нет HF_TOKEN в ~/.zshrc" >&2; exit 1; }

mkdir -p "$RUN_DIR"
kernel="$RUN_DIR/deep_pilot.kernel.py"
export STEPS ROWS GENERATIONS MAX_NEW MAX_PROMPT LR ADAPTER_STEP CLEAN TRAIN_CARD STAND_CARD UNTIL SKIP
# The parameters go above the module body as an env prelude: the pilot reads `os.environ` at
# import time, and there is nowhere else to put them inside a kernel.
python3 - "$kernel" <<'PY'
import json
import os
import pathlib
import sys

target = pathlib.Path(sys.argv[1])
src = pathlib.Path("labs/kaggle/deep_pilot.py").read_text(encoding="utf-8")

keys = ("STEPS", "ROWS", "GENERATIONS", "MAX_NEW", "MAX_PROMPT", "LR", "ADAPTER_STEP",
        "CLEAN",
        "TRAIN_CARD", "STAND_CARD", "UNTIL", "SKIP")
params = {key: os.environ[key] for key in keys if os.environ.get(key)}
prelude = "import os as _os\n_os.environ.update(%s)\n" % json.dumps(params)

head = src.index('"""', 3) + 3          # just past the module docstring
# `from __future__` must stay the first statement after the docstring, so the prelude goes
# below it when it is there.
fut = src.find("\nfrom __future__", head)
if fut != -1:
    head = src.index("\n", fut + 1) + 1
out = src[:head] + "\n" + prelude + src[head:]
token = os.environ["HF_TOKEN"]
needle = 'value = "__HF_TOKEN__"'
if needle not in out:
    raise SystemExit("в deep_pilot.py пропала заглушка токена")
out = out.replace(needle, "value = %s" % json.dumps(token))
target.write_text(out, encoding="utf-8")
print(json.dumps({"kernel": str(target), "params": params,
                  "ported_chars": len(out), "token_in_text": True}))
PY
[ $? -eq 0 ] || { echo "не собрался текст ядра" >&2; exit 1; }
if [ "${DRY:-}" = 1 ]; then
    echo "DRY: $kernel"
    exit 0
fi

echo "== kaggle: $NAME, steps=$STEPS rows=$ROWS gens=$GENERATIONS until=$UNTIL"
started=$(date +%s)
kagglex run "$kernel" --gpu --name "$NAME" --timeout "$KERNEL_TIMEOUT" \
    --wait-timeout "$WAIT_TIMEOUT" --out "$RUN_DIR" > "$RUN_DIR/run.json" 2> "$RUN_DIR/run.err"
rc=$?
elapsed=$(( $(date +%s) - started ))
printf '== rc=%s %ss\n' "$rc" "$elapsed"

python3 - "$RUN_DIR/run.json" <<'PY'
import json
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
raw = path.read_text(encoding="utf-8").strip()
if not raw:
    raise SystemExit("kagglex не оставил json")
data = json.loads(raw)
keep = {k: data.get(k) for k in ("ok", "status", "duration_s", "quota", "failure", "log")
        if data.get(k) is not None}
print(json.dumps(keep, ensure_ascii=False))
log = pathlib.Path(data.get("log") or "")
if not log.exists():
    raise SystemExit(0)
lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
for line in lines:
    if line.startswith(("STAGE ", "RESULT ", "DONE grpo", "DONE push", "DONE search", "DONE stand")):
        print(line[:400])
tail = [l for l in lines if l.strip()][-6:]
if tail:
    print("-- хвост лога")
    for line in tail:
        print("  " + line[:300])
PY
exit "$rc"
