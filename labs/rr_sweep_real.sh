#!/usr/bin/env bash
# Sweep the reranker layout on firebat against *real* documents.
#
# The first sweep used one fixed payload for every request, so most of the work came
# back from llama.cpp's prompt cache and every layout looked like 10 docs/s. The box is
# a 6-core Ryzen with SMT - 12 threads is not 12 cores - so the layout has to be measured
# on a stream of unseen documents, which is what the collection actually sends.
#
#   bash labs/rr_sweep_real.sh "3 2 4" "6 2 2" "3 1 6"
set -uo pipefail

GGUF=${GGUF:-/home/yegor/rrk-lab/edge150m-Q8_0.gguf}
PORT0=${PORT0:-8300}
CONC=${CONC:-12}
SECS=${SECS:-25}
DOCS=${DOCS:-240}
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
            >"/tmp/opencode/real-$port.log" 2>&1 &
    done
    sleep 12
    .venv/bin/python - "$count" "$slots" "$threads" "$CONC" "$SECS" "$DOCS" <<'PY'
import json, sys, threading, time, urllib.request

count, slots, threads, conc, secs, docs = (int(x) for x in sys.argv[1:7])
port0 = 8300
import psycopg
ns = "distill-ocr_uocr2-q4km-ru-20261028_giga_1024_2021b1ed"
with psycopg.connect("postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag") as conn:
    cur = conn.cursor()
    cur.execute(
        "SELECT text FROM eval_chunks WHERE ns=%s ORDER BY chunk_id LIMIT %s", (ns, docs)
    )
    texts = [row[0] for row in cur.fetchall()]

next_i = [0]
lock = threading.Lock()
done = [0]
errors = [0]
stop = time.monotonic() + secs

def take(n):
    with lock:
        start = next_i[0]
        if start + n > len(texts):
            return None
        next_i[0] = start + n
        return texts[start:start + n]

def call(port):
    batch = take(8)
    if batch is None:
        return
    body = {"query": f"вопрос {time.monotonic()}", "documents": batch}
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/rerank",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as response:
            response.read()
        with lock:
            done[0] += len(batch)
    except Exception:
        with lock:
            errors[0] += 1

def worker(port):
    while time.monotonic() < stop:
        call(port)

threads_list = []
for index in range(conc):
    port = port0 + index % count
    thread = threading.Thread(target=worker, args=(port,))
    thread.start()
    threads_list.append(thread)
for thread in threads_list:
    thread.join()
print(
    f"instances={count} slots={slots} threads={threads} conc={conc} "
    f"-> docs/s {done[0] / secs:.2f} (errors {errors[0]}, docs used {next_i[0]})",
    flush=True,
)
PY
}

for spec in "$@"; do
    layout ${spec}
done
stop_all
