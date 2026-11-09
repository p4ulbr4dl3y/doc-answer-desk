#!/usr/bin/env bash
# Push the SFT v2 run into a fresh Kaggle kernel and wait for it.
#
#   DRY=1 bash labs/kaggle/sft_run.sh                  # assemble the kernel, do not run it
#   MAX_STEPS=4 bash labs/kaggle/sft_run.sh            # four steps: the last gate before the run
#   ACCUM=4 LENS=27904 bash labs/kaggle/sft_run.sh     # the real one epoch run
#
# Same mechanics as `probe.sh`: a Kaggle run starts from an empty container, so everything the Mac
# would do between shell calls has to live inside the kernel, and the parameters travel as an env
# prelude above the module body. The token is compiled into the kernel text - reissue it later.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
cd "$ROOT" || exit 1

LENS=${LENS:-25856}
DATA=${DATA:-plain-v10-trl}
EPOCHS=${EPOCHS:-1}
ACCUM=${ACCUM:-4}
LR=${LR:-2e-4}
RANK=${RANK:-16}
CARDS=${CARDS:-2}
EVAL_STEPS=${EVAL_STEPS:-60}
LOGGING_STEPS=${LOGGING_STEPS:-5}
SAVE_STEPS=${SAVE_STEPS:-60}
HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-plain-v10-sft}
RESUME=${RESUME:-none}
MAX_STEPS=${MAX_STEPS:--1}
TRAIN_TIMEOUT=${TRAIN_TIMEOUT:-37000}
EXTRA=${EXTRA:-}
NAME=${NAME:-plain-v10-sft}
OUT=${OUT:-/tmp/kx-sft}
# A Kaggle GPU session is capped at 12 h; 8.6 h leaves room for the fetch, the adapter push, and
# one checkpoint that has to be written before the wall. The wait is a little longer than the
# kernel so a slow teardown still reports.
KERNEL_TIMEOUT=${KERNEL_TIMEOUT:-39600}
WAIT_TIMEOUT=${WAIT_TIMEOUT:-43200}
RUN_DIR="$OUT/$NAME-$(date +%H%M%S)"

eval "$(rg '^export KAGGLE' "$HOME/.zshrc")"
eval "$(rg '^export HF' "$HOME/.zshrc")"
[ -n "${KAGGLE_API_TOKEN:-}" ] || { echo "нет KAGGLE_API_TOKEN в ~/.zshrc" >&2; exit 1; }
[ -n "${HF_TOKEN:-}" ] || { echo "нет HF_TOKEN в ~/.zshrc" >&2; exit 1; }

mkdir -p "$RUN_DIR"
kernel="$RUN_DIR/sft_train.kernel.py"
export LENS DATA EPOCHS ACCUM LR RANK CARDS EVAL_STEPS SAVE_STEPS LOGGING_STEPS HUB RESUME \
    MAX_STEPS TRAIN_TIMEOUT EXTRA
python3 - "$kernel" <<'PY'
import json
import os
import pathlib
import sys

target = pathlib.Path(sys.argv[1])
src = pathlib.Path("labs/kaggle/sft_train.py").read_text(encoding="utf-8")

keys = ("LENS", "DATA", "EPOCHS", "ACCUM", "LR", "RANK", "CARDS", "EVAL_STEPS", "SAVE_STEPS",
        "LOGGING_STEPS", "HUB", "RESUME", "MAX_STEPS", "TRAIN_TIMEOUT", "EXTRA")
params = {key: os.environ[key] for key in keys if os.environ.get(key)}
prelude = "import os as _os\n_os.environ.update(%s)\n" % json.dumps(params)

head = src.index('"""', 3) + 3
fut = src.find("\nfrom __future__", head)
if fut != -1:
    head = src.index("\n", fut + 1) + 1
out = src[:head] + "\n" + prelude + src[head:]
needle = 'HF_TOKEN_LITERAL = "__HF_TOKEN__"'
if needle not in out:
    raise SystemExit("в sft_train.py пропала заглушка токена")
out = out.replace(needle, "HF_TOKEN_LITERAL = %s" % json.dumps(os.environ["HF_TOKEN"]))
target.write_text(out, encoding="utf-8")
print(json.dumps({"kernel": str(target), "params": params, "token_in_text": True}))
PY
[ $? -eq 0 ] || { echo "не собрался текст ядра" >&2; exit 1; }
if [ "${DRY:-}" = 1 ]; then
    echo "DRY: $kernel"
    exit 0
fi

echo "== kaggle: $NAME lens=$LENS epochs=$EPOCHS accum=$ACCUM cards=$CARDS max_steps=$MAX_STEPS"
started=$(date +%s)
# `WAIT=0` pushes and returns: on 7 November `GetKernelSessionStatus` started answering 403
# (token scope), so `--wait` could no longer tell a queued kernel from a hung one and gave up
# after 14 minutes while the kernel itself was fine. The kernel streams `logs/train.log` to the
# Hub, which is the authority on progress; the wrapper is not.
if [ "${WAIT:-1}" = 0 ]; then
    kagglex run "$kernel" --gpu --name "$NAME" --timeout "$KERNEL_TIMEOUT" --no-wait \
        --out "$RUN_DIR" > "$RUN_DIR/run.json" 2> "$RUN_DIR/run.err"
else
    kagglex run "$kernel" --gpu --name "$NAME" --timeout "$KERNEL_TIMEOUT" \
        --wait-timeout "$WAIT_TIMEOUT" --out "$RUN_DIR" > "$RUN_DIR/run.json" 2> "$RUN_DIR/run.err"
fi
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
# `data["log"]` is absent on a `--no-wait` run, and `Path("")` is `.`: the first version read a
# directory, raised IsADirectoryError, and threw away the error message that explained the failure.
log = pathlib.Path(data.get("log") or "")
if not log.is_file():
    raise SystemExit(0)
for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
    if line.startswith(("STAGE ", "RESULT ", "DONE train", "DONE fetch", "DONE packages")):
        print(line[:400])
PY
exit "$rc"
