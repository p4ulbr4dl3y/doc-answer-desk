#!/usr/bin/env bash
# Push the SFT window probe into a fresh Kaggle kernel and wait for the numbers.
#
#   bash labs/kaggle/probe.sh                      # 24576, 16384, 12288 - two steps each
#   LENS="24576" STEPS=2 bash labs/kaggle/probe.sh # one window, the question is only 24576
#   DRY=1 bash labs/kaggle/probe.sh                # assemble the kernel, do not run it
#
# Same mechanics as `run.sh`: a Kaggle run starts from an empty container, so everything the Mac
# did between shell calls has to live inside the kernel, and the parameters travel as an env
# prelude above the module body.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
cd "$ROOT" || exit 1

LENS=${LENS:-"24576 16384 12288"}
STEPS=${STEPS:-2}
LONGEST=${LONGEST:-4}
ROWS=${ROWS:-0}
EXTRA=${EXTRA:-}
NAME=${NAME:-sft-probe}
OUT=${OUT:-/tmp/kx-probe}
KERNEL_TIMEOUT=${KERNEL_TIMEOUT:-5400}
WAIT_TIMEOUT=${WAIT_TIMEOUT:-5400}
RUN_DIR="$OUT/$NAME-$(date +%H%M%S)"

eval "$(rg '^export KAGGLE' "$HOME/.zshrc")"
eval "$(rg '^export HF' "$HOME/.zshrc")"
[ -n "${KAGGLE_API_TOKEN:-}" ] || { echo "нет KAGGLE_API_TOKEN в ~/.zshrc" >&2; exit 1; }
[ -n "${HF_TOKEN:-}" ] || { echo "нет HF_TOKEN в ~/.zshrc" >&2; exit 1; }

mkdir -p "$RUN_DIR"
kernel="$RUN_DIR/sft_probe.kernel.py"
export LENS STEPS LONGEST ROWS EXTRA
python3 - "$kernel" <<'PY'
import json
import os
import pathlib
import sys

target = pathlib.Path(sys.argv[1])
src = pathlib.Path("labs/kaggle/sft_probe.py").read_text(encoding="utf-8")

keys = ("LENS", "STEPS", "LONGEST", "ROWS", "EXTRA")
params = {key: os.environ[key] for key in keys if os.environ.get(key)}
prelude = "import os as _os\n_os.environ.update(%s)\n" % json.dumps(params)

head = src.index('"""', 3) + 3
fut = src.find("\nfrom __future__", head)
if fut != -1:
    head = src.index("\n", fut + 1) + 1
out = src[:head] + "\n" + prelude + src[head:]
needle = 'HF_TOKEN_LITERAL = "__HF_TOKEN__"'
if needle not in out:
    raise SystemExit("в sft_probe.py пропала заглушка токена")
out = out.replace(needle, "HF_TOKEN_LITERAL = %s" % json.dumps(os.environ["HF_TOKEN"]))
target.write_text(out, encoding="utf-8")
print(json.dumps({"kernel": str(target), "params": params, "token_in_text": True}))
PY
[ $? -eq 0 ] || { echo "не собрался текст ядра" >&2; exit 1; }
if [ "${DRY:-}" = 1 ]; then
    echo "DRY: $kernel"
    exit 0
fi

echo "== kaggle: $NAME lens=($LENS) steps=$STEPS longest=$LONGEST"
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
print(json.dumps({k: data.get(k) for k in ("ok", "status", "duration_s", "quota", "failure")
                  if data.get(k) is not None}, ensure_ascii=False))
log = pathlib.Path(data.get("log") or "")
if not log.exists():
    raise SystemExit(0)
for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
    if line.startswith(("STAGE ", "RESULT ", "DONE probe", "DONE fetch", "DONE packages")):
        print(line[:400])
PY
exit "$rc"
