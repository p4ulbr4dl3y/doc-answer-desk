#!/usr/bin/env bash
# Watch the SFT run without opening Kaggle: the curve travels with every checkpoint.
#
#   bash labs/kaggle/watch.sh              # the last rows of logs/metrics.jsonl on the Hub
#   HUB=... bash labs/kaggle/watch.sh      # another run
#   LOG=/path/to.log bash labs/kaggle/watch.sh   # also tail a local copy of the kernel log
#
# Why this works at all: `lfm3_sft.py` pushes `logs/metrics.jsonl` together with every
# `checkpoint-N`, and the kernel prints a line every five optimizer steps plus a `PULSE` every
# five minutes. So there are three places to look, in order of freshness: the live kernel log in
# Kaggle, the local copy of that log, and this file - which lags by at most one checkpoint.
set -uo pipefail

HUB=${HUB:-p4ulbr4dl3y/ocrrag-lfm3-plain-v10-sft}
STEP_SECONDS=${STEP_SECONDS:-0}
TOTAL=${TOTAL:-0}

if [ -z "${HF_TOKEN:-}" ]; then
    eval "$(rg '^export HF' "$HOME/.zshrc")"
fi
[ -n "${HF_TOKEN:-}" ] || { echo "нет HF_TOKEN в ~/.zshrc" || exit 1; }

out=/tmp/ocrrag-metrics-$$.jsonl
code=$(curl -sL -w '%{http_code}' -H "Authorization: Bearer $HF_TOKEN" \
    "https://huggingface.co/${HUB}/resolve/main/logs/metrics.jsonl" -o "$out")
if [ "$code" != 200 ]; then
    echo "нет logs/metrics.jsonl в $HUB (http $code): прогон ещё не дошёл до первого чекпоинта"
    rm -f "$out"
    exit 1
fi

python3 - "$out" "$TOTAL" <<'PY'
import json
import sys

path, total = sys.argv[1], int(sys.argv[2] or 0)
rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
train = [row for row in rows if row.get("loss") is not None]
last = rows[-1] if rows else {}
if not train:
    print("файл есть, шагов ещё нет")
    raise SystemExit(0)
print(f"шагов записано {last.get('step')}" + (f" из {total}" if total else ""))
print(f"loss: первый {train[0]['loss']:.4f} → последний {train[-1]['loss']:.4f}")
evals = [row["eval_loss"] for row in rows if row.get("eval_loss") is not None]
if evals:
    print(f"eval_loss: {' '.join(f'{value:.4f}' for value in evals)}")
window = train[-5:]
print("последние шаги:")
for row in window:
    print(
        f"  step {row['step']:>4}  ep {row.get('epoch')}  loss {row.get('loss'):.4f}"
        f"  vram {row.get('peak_vram_gib')}  {row.get('elapsed_min')} мин"
        + (f"  eta {row['eta_min']} мин" if row.get("eta_min") else "")
    )
if last.get("eta_min"):
    print(f"до конца эпохи ~{last['eta_min'] / 60:.1f} ч")
PY
rm -f "$out"

if [ -n "${LOG:-}" ] && [ -r "$LOG" ]; then
    echo "-- хвост лога $LOG"
    tail -n 12 "$LOG" | cut -c1-200
fi
