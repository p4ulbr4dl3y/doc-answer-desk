#!/bin/bash
# One pulse of the run: what the trainer is doing, and whether the world around it still holds.
#
# Why a script and not a human reading the log: the failure modes of this pipeline are not crashes.
# A run can sit on `|gn| nan` for six hours with a loss that looks fine, a VM can be reclaimed with
# the job still "running" in colabx's books, and a resumed job can silently start over. Each of
# those was found late, by accident, while looking at something else. The pulse is one line, so a
# glance is enough, and a number that has not moved is visible as a number.
#
# Read-only on purpose: deciding to flip `FRESH`, stop a run or restart a job needs a commit and a
# judgment, and a script that edits the config while a watchdog re-reads it is how a run eats itself.
#
#   bash labs/colab/pulse.sh          # one pulse
#   sleep 1800; bash labs/colab/pulse.sh
#
# Exit codes: 0 run is training, 2 no session, 3 session but no live training process, 1 finished.
set -u
cd "$(dirname "$0")/../.." || exit 1
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

RUN=$(sed -n 's/^RUN=//p' labs/colab/run.env)
HUB=$(sed -n 's/^HUB_REPO=//p' labs/colab/run.env)
LOG=$HOME/.cache/ocrrag/lfm3/pulse.log
mkdir -p "$(dirname "$LOG")"
say() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }

FLAGS=$(bash labs/colab/who.sh 2>/dev/null)
if [ -z "$FLAGS" ]; then
  say "$RUN: сессии нет — watchdog должен поднять заново"
  exit 2
fi

out=$(timeout 150 colabx $FLAGS sh '
tr "\r" "\n" < /content/.colabx/jobs/resume/out.log > /tmp/o.txt 2>/dev/null
echo "STEPS=$(rg -c "step [0-9]+ ep" /tmp/o.txt || echo 0)"
echo "LAST=$(rg "step [0-9]+ ep" /tmp/o.txt | tail -1)"
echo "NAN=$(rg "step [0-9]+ ep" /tmp/o.txt | tail -20 | rg -c "\|gn\| nan" || echo 0)"
echo "LOSSNAN=$(rg "step [0-9]+ ep" /tmp/o.txt | tail -5 | rg -c "loss nan" || echo 0)"
echo "DROPPED=$(rg "dropped [0-9]+ over-long" /tmp/o.txt | tail -1)"
echo "REPORT=$(rg "above max_length" /tmp/o.txt | tail -1)"
echo "DONE=$(rg -c "train_runtime" /tmp/o.txt || echo 0)"
echo "FRESHSEEN=$(rg -o "fresh=[01]" /tmp/o.txt | tail -1)"
echo "PULLED=$(rg -o "pulled [0-9]+ checkpoints" /tmp/o.txt | tail -1)"
' --timeout 120 2>/dev/null)
body=$(printf '%s' "$out" | python3 -c 'import json,sys
for line in sys.stdin.read().splitlines():
    line = line.strip()
    if line.startswith("{"):
        try: print(json.loads(line).get("stdout") or "")
        except Exception: pass' 2>/dev/null)
field() { printf '%s\n' "$body" | sed -n "s/^$1=//p" | head -1; }
last=$(field LAST)
step=$(printf '%s' "$last" | sed -n 's/.*step \([0-9]*\) ep.*/\1/p')
progress=$(printf '%s' "$last" | sed -n 's/.*[ |:]\([0-9][0-9]*\/[0-9][0-9]*\) \[.*/\1/p')
loss=$(printf '%s' "$last" | sed -n 's/.*loss \([^ ]*\) .*/\1/p')
gn=$(printf '%s' "$last" | sed -n 's/.*|gn| \([^ ]*\).*/\1/p')
nan=$(field NAN); lossnan=$(field LOSSNAN); done_flag=$(field DONE)
freshseen=$(field FRESHSEEN); pulled=$(field PULLED)
dropped=$(field DROPPED); report=$(field REPORT)

# Checkpoints live on the hub, not on a VM that can vanish: the count is the only proof of progress
# that survives a reclaim, and the first one is the moment `FRESH=1` has to be turned off.
# The eval curve is not in the session log: a reclaimed session starts a new log, and the numbers
# that matter live in the checkpoints on the hub. `trainer_state.json` of the newest checkpoint holds
# the whole `log_history`, so one small download replaces guessing from a log that may have rotated.
state=$(timeout 180 uv run python - "$HUB" <<'PYEOF' 2>/dev/null || true
import json, sys
from huggingface_hub import HfApi, hf_hub_download
api, repo = HfApi(), sys.argv[1]
files = [s.rfilename for s in api.model_info(repo).siblings]
cks = sorted({int(f.split("/")[0].split("-")[1]) for f in files if f.startswith("checkpoint-")})
print(f"CK={len(cks)}")
if cks:
    path = hf_hub_download(repo, f"checkpoint-{cks[-1]}/trainer_state.json", force_download=True)
    state = json.load(open(path))
    evals = [h for h in state.get("log_history", []) if "eval_loss" in h]
    print("BEST=" + (f"{state['best_metric']:.5f}" if state.get("best_metric") else "?"))
    print("EVALHIST=" + " ".join(f"{h['step']}:{h['eval_loss']:.4f}" for h in evals[-8:]))
PYEOF
)
ck=$(printf '%s\n' "$state" | sed -n 's/^CK=//p')
best=$(printf '%s\n' "$state" | sed -n 's/^BEST=//p')
evalhist=$(printf '%s\n' "$state" | sed -n 's/^EVALHIST=//p')

vram=$(printf '%s' "$last" | sed -n 's/.*vram \([0-9.]*\)GiB.*/\1/p')
say "$RUN: $progress шаг $step loss ${loss:-?} |gn| ${gn:-?} vram ${vram:-?}GiB | чекпоинтов: $ck | лучший eval: ${best:-?} | nan gn: $nan/20, nan loss: $lossnan/5"
[ -n "$evalhist" ] && say "  eval_loss (шаг:значение): $evalhist"
[ -n "$freshseen" ] && say "  сессия: $freshseen, ${pulled:-чекпоинты не тянулись}"
[ -n "$freshseen" ] && [ "$freshseen" = "fresh=1" ] && say "  ВНИМАНИЕ: восстановление с FRESH=1 — прогон начнётся с нуля"
[ -n "$dropped" ] && say "  $dropped"
[ -n "$report" ] && say "  $report"
[ -n "$lossnan" ] && [ "$lossnan" -gt 0 ] 2>/dev/null && say "  СТОП: loss nan — обучение сломано"
[ -n "$done_flag" ] && [ "$done_flag" -ge 1 ] 2>/dev/null && { say "  train_runtime напечатан — прогон закончен"; exit 1; }
exit 0
