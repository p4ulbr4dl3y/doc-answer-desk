#!/usr/bin/env bash
# Sweep the reranker layout on firebat: how many instances, how many slots each.
#
# The reranker is the bottleneck of the whole collection: every search reranks 40
# candidates and the teacher waits for it. On the CPU the throughput is not the
# core count but the number of parallel slots: a rerank request is one task per
# document, and a slot processes one task at a time. More slots, more docs per
# second - as long as the cores are not the limit (they are not: the load stays
# near 1 on 12 cores).
#
#   bash labs/rr_sweep.sh
set -uo pipefail

GGUF=${GGUF:-/home/yegor/rrk-lab/edge150m-Q8_0.gguf}
PORT0=${PORT0:-8200}
CONC=${CONC:-12}
SECS=${SECS:-12}

stop_all() {
    pkill -f "edge150m-Q8_0.gguf" || true
    sleep 2
}

layout() {
    local count=$1 slots=$2 threads=$3
    stop_all
    for index in $(seq 0 $((count - 1))); do
        local port=$((PORT0 + index))
        nohup llama-server -m "$GGUF" --rerank --pooling rank -ngl 99 \
            -c $((8192 * slots)) -b 8192 -ub 3072 -t "$threads" -tb "$threads" \
            -np "$slots" --port "$port" --host 127.0.0.1 \
            >"/tmp/opencode/sweep-$port.log" 2>&1 &
    done
    sleep 12
    python3 - "$count" "$slots" "$threads" "$CONC" "$SECS" <<'PY'
import json, sys, threading, time, urllib.request
count, slots, threads, conc, secs = (int(x) for x in sys.argv[1:6])
port0 = 8200
body = json.load(open("/tmp/rr_payload40.json"))
done = [0]
lock = threading.Lock()
stop = time.monotonic() + secs

def call(port):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/rerank",
        data=json.dumps({"query": body["query"], "documents": body["documents"][:8]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as response:
        response.read()

def worker(port):
    while time.monotonic() < stop:
        try:
            call(port)
        except Exception:
            pass
        with lock:
            done[0] += 1

threads_list = []
for index in range(conc):
    port = port0 + index % count
    thread = threading.Thread(target=worker, args=(port,))
    thread.start()
    threads_list.append(thread)
for thread in threads_list:
    thread.join()
print(f"instances={count} slots={slots} threads={threads} conc={conc} -> docs/s {done[0] * 8 / secs:.2f}", flush=True)
PY
}

for spec in "$@"; do
    layout ${spec}
done
stop_all
