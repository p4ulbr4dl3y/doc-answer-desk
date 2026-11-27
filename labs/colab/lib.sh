#!/usr/bin/env bash
# Long remote work without pinning a local core.
#
# `colabx sh` waits for the answer inside `colab exec`, and that wait is an active loop: a
# 15-minute pilot pins one local core at ~100% for the whole 15 minutes, on a laptop whose only
# job is to read the last line. The VM does not need the wait either - the process is its own
# once started. So a long step is started detached, its exit code is written to a file, and the
# local side polls in calls that last seconds.
#
# Usage, with ACC set: detach NAME LOCAL_SCRIPT [seconds]; rc=$(await_job NAME [interval]).

rsh() {  # rsh "remote command" [timeout] -> remote stdout, without the JSON envelope
    local cmd=$1 limit=${2:-300} out
    out=$(timeout "$limit" colabx -a "${ACC:?ACC}" sh "$cmd" --timeout "$((limit - 20))" 2>/dev/null)
    # `python3`, not `uv run python`: this runs on every poll, and `uv run` syncs the project
    # first - a second of work and a network round trip to read one line.
    printf '%s' "$out" | python3 -c 'import json,sys
raw = sys.stdin.read().strip().splitlines() or [""]
try:
    d = json.loads(raw[-1])
except Exception:
    sys.exit(0)
if not d.get("ok", True):
    print(d.get("error", "remote call failed"), file=sys.stderr)
    sys.exit(3)
print(d.get("stdout", ""), end="")' 2>/dev/null
}

detach() {  # detach NAME LOCAL_SCRIPT [timeout_seconds]
    local name=$1 script=$2 limit=${3:-14400}
    if ! rsh 'echo up' 90 | grep -q up; then
        echo "нет живой сессии на $ACC: colabx -a $ACC up --gpu T4" >&2
        return 1
    fi
    rsh 'mkdir -p /content/logs' 120 >/dev/null
    timeout 600 colabx -a "$ACC" put "$script" "/content/logs/$name.cmd" --timeout 580 >/dev/null ||
        { echo "не удалось залить $script" >&2; return 1; }
    # `timeout` on the VM too: a detached job whose card is gone would otherwise sit in `running`
    # forever, and every later poll would say the same thing.
    rsh "rm -f /content/logs/$name.rc
         setsid nohup timeout $limit bash /content/logs/$name.cmd >/content/logs/$name.log 2>&1 </dev/null &
         echo started" 200 | grep -q started
}

await_job() {  # await_job NAME [interval] -> prints the exit code
    local name=$1 interval=${2:-45} line rc="" misses=0
    while :; do
        sleep "$interval"
        # One call per poll: the exit code if there is one, otherwise the last log line, so the
        # local log still shows progress while nothing is spinning.
        line=$(rsh "if [ -f /content/logs/$name.rc ]; then echo \"rc=\$(cat /content/logs/$name.rc)\";
                    else tail -1 /content/logs/$name.log 2>/dev/null; fi" 120 | tail -1) || misses=$((misses + 1))
        case "$line" in
        rc=*) rc=${line#rc=}; break ;;
        "") ;;
        *) misses=0; printf '   %s\n' "$line" ;;
        esac
        # Three empty polls in a row mean the box is gone, not that the job is quiet: stop
        # instead of polling a dead session until the heat death of the account.
        [ "$misses" -ge 3 ] && { echo "сессия $ACC не отвечает" >&2; rc=125; break; }
    done
    printf '%s' "$rc"
}

tail_job() {  # tail_job NAME [lines]
    rsh "tail -${2:-40} /content/logs/$1.log" 120
}
