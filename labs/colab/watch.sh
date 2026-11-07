#!/usr/bin/env bash
# Watch the rented box instead of remembering it: ping, health, and a loud exit when it breaks.
#
#   ACC=pb PORTS="8083 9101" bash labs/colab/watch.sh
#   ACC=pb ONCE=1 bash labs/colab/watch.sh        # одна проверка, без цикла
#
# The keepalive ping and the health check are the same call on purpose: a cell every five minutes
# both resets Colab's idle clock (~90 min on the free tier) and returns the state, so watching costs
# nothing extra. Two pollers would collide instead - one `colabx` call per five minutes is already
# more interruption than a session that is being written to needs.
#
# What counts as "something happened", and why the exit code carries it: a background job that
# fails wakes the agent, a job that merely prints is read later by nobody. So the loop survives only
# while the box is healthy, and anything else ends it:
#
#   no answer xN    - the runtime is gone, and `/content` (binaries, models, rows) went with it
#   no GPU          - the card was reclaimed: the stand now runs on two vCPU, which is a different
#                     machine and a different experiment
#   disk low        - `/content` is a one-session scratch disk, and a full one fails mid-run
#   port down xN    - a server the stand needs stopped answering (N cycles, because a restart is
#                     normal and a dead server is not)
#
# `PORTS` is empty by default: which ports must answer depends on what is being run, and a watcher
# that declares a stand broken because its server has not started yet is a watcher nobody keeps.
#
# The state itself comes from `labs/colab/probe.py`, run on the box - one python file instead of a
# shell one-liner whose quoting has four layers. Its own failure to produce a line is a fault too:
# a watcher that cannot read the box must not report a healthy one.
set -uo pipefail

REPO=${REPO:-$(cd "$(dirname "$0")/../.." && pwd)}
ACC=${ACC:-pb}
SESSION=${SESSION:-}
INTERVAL=${INTERVAL:-300}
PORTS=${PORTS:-}
DISK_MIN=${DISK_MIN:-5}
MAX_FAILS=${MAX_FAILS:-3}
ONCE=${ONCE:-0}
STATUS_EVERY=${STATUS_EVERY:-12}

export PATH="$HOME/.local/bin:$PATH"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY

fails=0
cycle=0
port_counts=""

count_of() { printf '%s\n' $port_counts | sed -n "$1p"; }
set_count() {
    port_counts=$(printf '%s\n' $port_counts | awk -v i="$1" -v v="$2" '{ if (NR == i) print v; else print }')
    port_counts=$(printf '%s' "$port_counts" | tr '\n' ' ')
}
for port in $PORTS; do port_counts="$port_counts 0"; done
port_counts=${port_counts# }

while :; do
    cycle=$((cycle + 1))
    ts=$(date -u +%FT%TZ)
    raw=$(timeout 150 colabx -a "$ACC" ${SESSION:+-s "$SESSION"} exec --timeout 120 \
        "$REPO/labs/colab/probe.py" --ports $PORTS 2>&1)
    if ! printf '%s' "$raw" | rg -q '"ok": *true'; then
        fails=$((fails + 1))
        echo "$ts cycle#$cycle BOX UNREACHABLE ($fails/$MAX_FAILS): $(printf '%s' "$raw" | head -c 300)"
        if [ "$fails" -ge "$MAX_FAILS" ]; then
            echo "FAULT: сеанс $ACC не отвечает $fails циклов подряд - /content вместе с ним пропал"
            exit 1
        fi
        sleep "$INTERVAL"
        continue
    fi
    fails=0

    state=$(printf '%s' "$raw" | python3 -c '
import json, sys
envelope = json.load(sys.stdin)
line = (envelope.get("stdout") or "").strip().splitlines()
print(line[-1] if line else "")')
    fields=$(printf '%s' "$state" | python3 -c '
import json, sys
try:
    box = json.loads(sys.stdin.read() or "{}")
except ValueError:
    box = {}
if not isinstance(box, dict) or "gpu" not in box:
    sys.exit(1)
print("gpu=" + (box.get("gpu") or ""))
print("vram_used=%s" % box.get("vram_used", -1))
print("vram_total=%s" % box.get("vram_total", -1))
print("disk_free_gb=%s" % box.get("disk_free_gb", -1))
for port, up in (box.get("ports") or {}).items():
    print("port_%s=%s" % (port, "up" if up else "down"))') || {
        echo "$ts cycle#$cycle BAD PROBE: $(printf '%s' "$state" | head -c 200)"
        exit 1
    }

    gpu=$(printf '%s' "$fields" | sed -n 's/^gpu=//p')
    vram=$(printf '%s' "$fields" | sed -n 's/^vram_used=//p')
    total=$(printf '%s' "$fields" | sed -n 's/^vram_total=//p')
    disk=$(printf '%s' "$fields" | sed -n 's/^disk_free_gb=//p')

    if [ -z "$gpu" ]; then
        echo "FAULT: бокс $ACC без GPU - карту забрали, стенд поедет на двух vCPU"
        exit 1
    fi
    if [ "$disk" != "-1" ] && [ "$(printf '%.0f' "$disk")" -lt "$DISK_MIN" ]; then
        echo "FAULT: на /content осталось ${disk}G (< ${DISK_MIN}G) - прогон упадёт на записи"
        exit 1
    fi

    note=""
    index=0
    for port in $PORTS; do
        index=$((index + 1))
        count=$(count_of "$index")
        count=${count:-0}
        if [ "$(printf '%s' "$fields" | sed -n "s/^port_$port=//p")" = "up" ]; then
            count=0
        else
            count=$((count + 1))
            note="$note :$port down($count/$MAX_FAILS)"
            if [ "$count" -ge "$MAX_FAILS" ]; then
                echo "$ts cycle#$cycle :$port молчит $count циклов - сервер, на который смотрит стенд, умер или не поднялся"
                exit 1
            fi
        fi
        set_count "$index" "$count"
    done

    extra=""
    if [ $((cycle % STATUS_EVERY)) -eq 1 ]; then
        extra=" $(timeout 100 colabx -a "$ACC" job ls 2>/dev/null \
            | rg -o '"(job|state)": *"[^"]*"' | tr -d '"' | tr '\n' ' ' | head -c 400)"
    fi
    echo "$ts cycle#$cycle OK gpu=$gpu vram=${vram}/${total}M disk=${disk}G$note$extra"

    [ "$ONCE" = "1" ] && exit 0
    sleep "$INTERVAL"
done
