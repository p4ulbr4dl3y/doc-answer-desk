#!/usr/bin/env bash
# The eval_chunks index inside the box, restored from the dump in the artefacts.
#
# The row count is the gate, not decoration: 2397 is the deployed `..._2021b1ed` namespace's size,
# and a stand against a short table reports coverage zeros that read exactly like a searcher
# failure. The count is also what tells a half-restored table (schema loaded, rows still streaming)
# from a finished one.
set -uo pipefail

export PGPORT=55432
export PGPASSWORD=ocrrag
export PGOPTIONS='--client-min-messages=warning'

psql -h 127.0.0.1 -U ocrrag -d ocrrag -q -c "create extension if not exists vector" || exit 1
# The dump's own `\connect`/`SET` backslash commands have no meaning through a piped psql.
grep -v '^\\' /content/artefacts/pg/eval_chunks.sql |
    psql -h 127.0.0.1 -U ocrrag -d ocrrag -q || exit 1
gzip -dc /content/artefacts/pg/eval_chunks.csv.gz |
    psql -h 127.0.0.1 -U ocrrag -d ocrrag -q -c "\copy eval_chunks from stdin with (format csv)" ||
    exit 1

rows=$(psql -h 127.0.0.1 -U ocrrag -d ocrrag -tAc "select count(*) from eval_chunks")
echo "   eval_chunks: $rows строк"
printf '%s' "$rows" | grep -qx 2397 || {
    echo "в eval_chunks $rows строк, ожидалось 2397" >&2
    exit 1
}
