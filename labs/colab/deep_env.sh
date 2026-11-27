#!/usr/bin/env bash
# Bring the served retrieval stand up inside one Colab box, from files, with no NAT in the path.
#
#   bash labs/colab/deep_env.sh
#   ACC=kathryn bash labs/colab/deep_env.sh
#
# Why move it: the reward has to come from the same environment the deployment runs, and that
# environment is five layers on a box behind NAT. Reaching it over a tunnel costs ~20 s per search
# and dies with the home network - twice in one night - and a GRPO step pays that cost for every
# tool call. A pilot at 2.5 minutes per step is a night spent finding out nothing.
#
# Why it is still the same environment: nothing in the pipeline changes. Same plugins, same spec
# keys, same llama.cpp builds, same ggufs, and the store is the same postgres with the same
# pgvector index restored from a dump of the serving table - not cosine in numpy, which would be
# a different ranking under a convincing name. The parity gate (`deep_env_parity.py`) then asks
# both stands the same thirty questions.
#
# The dump and the ggufs are prepared on the serving box once:
#   ssh firebat 'docker exec ocrrag-pgvector pg_dump -U ocrrag -d ocrrag --schema-only -t eval_chunks' \
#       > ~/.cache/ocrrag/corpus/deep-pg/eval_chunks.sql
#   ssh firebat 'docker exec -i ocrrag-pgvector psql -U ocrrag -d ocrrag' <<'SQL' | gzip > .../eval_chunks.csv.gz
#   \copy (select ... from eval_chunks where ns = '...2021b1ed') to stdout with (format csv)
#   SQL
set -uo pipefail

ACC=${ACC:-extra}
CORPUS=${CORPUS:-$HOME/.cache/ocrrag/corpus/deep-pg}
GGUF=$CORPUS/gguf
EMBEDDER=giga-embeddings-480m-0826-q8_0.gguf
RERANKER=edge150m-Q8_0.gguf
ARTEFACTS=${ARTEFACTS:-p4ulbr4dl3y/ocrrag-deep-env}
PORT=${PORT:-9101}
TOKEN_FILE=${TOKEN_FILE:-$HOME/.cache/ocrrag/deep-trace/env.token}

cd "$(dirname "$0")/../.." || exit 1

[ -f "$TOKEN_FILE" ] || { echo "нет токена среды $TOKEN_FILE" >&2; exit 1; }
[ -n "${HF_TOKEN:-}" ] || { echo "нужен HF_TOKEN: артефакты среды лежат в $ARTEFACTS" >&2; exit 1; }

echo "== session"
timeout 900 colabx -a "$ACC" up --gpu T4 >/dev/null || exit 1
box() { timeout "${2:-900}" colabx -a "$ACC" sh "$1" --timeout "$((${2:-900} - 20))" 2>/dev/null; }
# `box` hands back colabx's JSON envelope, so anything consumed by the shell (a path, a status)
# goes through `txt`: a raw envelope pasted into the next command ran as `{session:: not found`.
txt() { box "$@" | uv run python -c 'import json,sys; d=json.load(sys.stdin); print(d.get("stdout",""), end="")' 2>/dev/null; }
if box 'pgrep -f "lfm3_sft[.]py" >/dev/null && echo training || echo free' 200 | grep -q training; then
    echo "на $ACC идёт обучение - среда и тренер не делят карту" >&2
    exit 1
fi

echo "== files"
tar czf /tmp/deep-env.tgz labs packages || exit 1
# A long `sh` call wedges the client and not the box: the first run of this script sat nine
# minutes on `tar xzf` of a 2.6 MB tarball, the box never received `labs/`, and the chain died at
# "== files" with the tarball already uploaded. Short calls, retried, and each one says whether the
# work actually landed - the retry is the check, not a sleep.
sh_retry() { # sh_retry <cmd> [tries]
    local i
    for i in $(seq 1 "${2:-5}"); do
        timeout 120 colabx -a "$ACC" ${SESSION:+-s "$SESSION"} sh "$1" \
            --timeout 60 --retries 2 >/dev/null 2>&1 && return 0
        sleep 5
    done
    return 1
}
sh_retry 'mkdir -p /content/gguf /content/spec /content/logs && echo ok' || exit 1
timeout 1800 colabx -a "$ACC" put /tmp/deep-env.tgz /content/deep-env.tgz --timeout 1700 >/dev/null || exit 1
timeout 300 colabx -a "$ACC" put "$TOKEN_FILE" /content/env.token --timeout 280 >/dev/null || exit 1
printf '%s' "$HF_TOKEN" > /tmp/hf-token-env
timeout 300 colabx -a "$ACC" put /tmp/hf-token-env /content/.hf_token --timeout 280 >/dev/null || exit 1
rm -f /tmp/hf-token-env
sh_retry 'cd /content && tar xzf deep-env.tgz && test -f labs/colab/eval.sh && echo unpacked' || {
    echo "распаковка не подтвердилась: colabx -a $ACC sh 'ls /content'" >&2
    exit 1
}

# Plugins are found by entry point, so the packages must be installed, not merely on the path;
# `--no-deps` because the image already carries the heavy ones and this install is about the
# entry points. The OCR plugins then come off: the registry loads every registered plugin, and
# one of them drags paddle and tensorflow onto a two-vCPU box for nothing.
box 'cd /content
     for p in packages/*/; do pip install -q --no-deps -e "$p" 2>/dev/null || echo "   fail $p"; done
     pip uninstall -y -q ocrrag-plugin-ocr-unlimited ocrrag-plugin-ocr-paddle \
        ocrrag-plugin-contextualizer-llm ocrrag-plugin-connector-files >/dev/null 2>&1
     pip install -q pypdfium2 httpx pydantic-settings "psycopg[binary]" psycopg-pool >/dev/null 2>&1
     python -c "from importlib.metadata import entry_points as e; print(\"   plugins:\", [x.name for x in e(group=\"ocrrag.ocr\")], [x.name for x in e(group=\"ocrrag.answerer\")])"' 1800 || exit 1

# The artefacts come from the hub, not from this machine: the home uplink pushes 600 MB in two
# minutes, while the LAN between the Mac and the serving box measured 23 KB/s - six hours for
# one gguf, which is how a "quick" transfer eats a night.
# `hf download` on this image parses a second pattern as a filename and ignores `--include`;
# the python API takes the same patterns and does not change its mind between versions.
box 'export HF_TOKEN=$(cat /content/.hf_token 2>/dev/null)
     pip install -q huggingface_hub >/dev/null 2>&1
     python -c "from huggingface_hub import snapshot_download as d; d(\"'"$ARTEFACTS"'\", repo_type=\"dataset\", allow_patterns=[\"gguf/*\", \"pg/*\"], local_dir=\"/content/artefacts\")" 2>&1 | tail -2
     ls /content/artefacts/gguf /content/artefacts/pg' 1800 || exit 1
# The embedder leaves firebat as ten parts: one 520 MB PUT dies with `SSL: UNEXPECTED_EOF` on that
# box, while ten 52 MB PUTs land in a minute. Reassembly is local, so it is a `cat` and a size.
box 'cd /content/artefacts/gguf
     [ -f giga-embeddings-480m-0826-q8_0.gguf ] || cat parts/emb-part-* > giga-embeddings-480m-0826-q8_0.gguf
     stat -c "%s %n" giga-embeddings-480m-0826-q8_0.gguf edge150m-Q8_0.gguf' 600 || exit 1

echo "== llama.cpp"
# `env --llamacpp` unpacks a CPU build and, next to it, a CUDA tarball with the same directory
# name. Unpacking the second over the first is what puts `libggml-cuda.so` in place: without it
# `--list-devices` prints `(none)`, every search lands on two vCPU, and one call takes minutes.
timeout 1800 colabx -a "$ACC" env --llamacpp >/dev/null || exit 1
binary=$(txt 'cd /content/.colabx/llama
     tar xzf llama-b*-bin-ubuntu-cuda-*.tar.gz 2>/dev/null
     ls llama-b*/llama-server | head -1 | xargs -r readlink -f' 600 | tail -1)
[ -n "$binary" ] || { echo "llama-server не найден" >&2; exit 1; }
# `cudart-*` matches the directory *and* the tarball next to it, and the space between them makes
# LD_LIBRARY_PATH one bogus path: llama.cpp then starts without CUDA, prints no error, and every
# search runs on two vCPU (304 s instead of 2 s). Only directories, and only the first one.
box "export LD_LIBRARY_PATH=\$(ls -d /content/.colabx/llama/cudart-*/ | head -1):\$LD_LIBRARY_PATH; $binary --list-devices 2>&1 | tail -2" 300
echo "   $binary"

echo "== postgres + pgvector"
# pgvector is not in Ubuntu's repositories: the extension is built against the server's headers.
# Without the build the stand fails at CREATE EXTENSION, after everything else has been uploaded.
box 'export DEBIAN_FRONTEND=noninteractive
     apt-get -qq update >/dev/null 2>&1
     apt-get -qq install -y postgresql postgresql-server-dev-all build-essential >/dev/null 2>&1
     [ -d /content/pgvector ] || git clone -q --depth 1 --branch v0.8.0 https://github.com/pgvector/pgvector.git /content/pgvector
     cd /content/pgvector && make -s >/dev/null 2>&1 && make install >/dev/null 2>&1 && echo "   pgvector built"' 2400

# The store's `dsn` is part of the index fingerprint and the namespace must match the deployed
# one byte for byte, so the box keeps the plugin's default DSN and postgres moves to its port.
box 'sed -i "s/^port = 5432/port = 55432/" /etc/postgresql/*/main/postgresql.conf
     service postgresql start >/dev/null 2>&1 || pg_ctlcluster $(ls /usr/lib/postgresql | head -1) main start
     su postgres -c "psql -tAc \"select 1 from pg_roles where rolname='\''ocrrag'\''\"" | grep -q 1 || \
        su postgres -c "psql -qc \"create role ocrrag login password '\''ocrrag'\'' superuser\"" >/dev/null
     su postgres -c "psql -tAc \"select 1 from pg_database where datname='\''ocrrag'\''\"" | grep -q 1 || \
        su postgres -c "createdb -O ocrrag ocrrag"
     echo "   db ready"' 600

box 'export PGPORT=55432 PGPASSWORD=ocrrag
     psql -h 127.0.0.1 -U ocrrag -d ocrrag -q -c "create extension if not exists vector"
     grep -v "^\\\\" /content/artefacts/pg/eval_chunks.sql | psql -h 127.0.0.1 -U ocrrag -d ocrrag -q
     gzip -dc /content/artefacts/pg/eval_chunks.csv.gz | psql -h 127.0.0.1 -U ocrrag -d ocrrag -q \
        -c "\\copy eval_chunks from stdin with (format csv)"
     printf "   rows "; psql -h 127.0.0.1 -U ocrrag -d ocrrag -tAc "select count(*) from eval_chunks"
     psql -h 127.0.0.1 -U ocrrag -d ocrrag -tAc "select count(*) from eval_chunks" | grep -qx 2397' 1800

echo "== servers"
# A rerun after a half-finished stand leaves bound ports behind, and llama.cpp then exits with
# `address already in use` while the health check reads the *old* server's answer. `-sTCP:LISTEN`
# matters: plain `lsof -ti:PORT` matches clients too and kills the env server on its own port.
box 'for port in 8098 8200; do pids=$(lsof -ti:$port -sTCP:LISTEN 2>/dev/null); [ -n "$pids" ] && kill $pids; done; sleep 1; echo "   ports free"' 120
# Same flags the deployed ones run with: the embedder needs the large physical batch for a table
# chunk, the reranker needs `--pooling rank`. Only `-ngl` differs - the deployed pair is CPU.
box "export LD_LIBRARY_PATH=\$(ls -d /content/.colabx/llama/cudart-*/ | head -1):\$LD_LIBRARY_PATH
     setsid nohup $binary -m /content/artefacts/gguf/$EMBEDDER --embeddings --pooling mean -ngl 99 -c 8192 -b 8192 -ub 8192 -np 1 \
        --port 8098 --host 127.0.0.1 >/content/logs/embed.log 2>&1 </dev/null & echo '   embedder started'" 120
# `-ub 1024` fails on the first real search: the plugin sends eight documents of up to 2400
# chars in one batch (~1900 tokens) and llama.cpp rejects it as larger than the physical batch.
box "export LD_LIBRARY_PATH=\$(ls -d /content/.colabx/llama/cudart-*/ | head -1):\$LD_LIBRARY_PATH
     setsid nohup $binary -m /content/artefacts/gguf/$RERANKER --rerank --pooling rank -ngl 99 -c 16384 -b 8192 -ub 3072 -np 1 \
        --port 8200 --host 127.0.0.1 >/content/logs/rerank.log 2>&1 </dev/null & echo '   reranker started'" 120
for port in 8098 8200; do
    box "for i in \$(seq 1 150); do curl -s -m 2 -o /dev/null http://127.0.0.1:$port/health && break; sleep 2; done
         printf '   :$port '; curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://127.0.0.1:$port/health" 400
done

echo "== spec"
cat > /tmp/deep-box.yaml <<'YAML'
# The stand inside one box: the serving pipeline with local addresses. The answerer stage is the
# deploy deep pass, and the env server reads its limits from it - that is why the numbers live
# here rather than in the server.
version: "2"
corpus: distill-ocr
corpus_version: uocr2-q4km-ru-20261028

options:
  budget: {deadline_s: 7200, stage_deadline_s: 7200, escalation_s: 1800}
  chunk: {max_tokens: 800, overlap: 120, min_tokens: 24}
  embed: {batch: 16}
  retrieve: {k: 40, mode: dense}
  rerank: {top_n: 40}
  answer:
    max_citations: 5
    prompt: cite_v1
    auto_citations: false
    context: {max_per_document: 3, reorder: true}

stages:
  - {port: ocr, plugin: replay, config: {require_stop: false, skip_broken: true, strict_parse: false}}
  - {port: chunker, plugin: layout, config: {tokenizer_path: ""}}
  - port: embedder
    plugin: giga
    config: {base_url: "http://127.0.0.1:8098", dim: 1024, timeout_s: 600}
  - port: store
    plugin: pgvector
    # No `dsn`: the store's config is part of the index fingerprint, and the namespace must
    # come out byte-identical to the deployed one. Postgres here listens on the default
    # port of the plugin (55432), which is what the deployed spec leaves implicit.
    config: {dim: 1024, table: eval_chunks}
  - port: reranker
    plugin: llamacpp
    config: {base_url: "http://127.0.0.1:8200", model: ru-reranker-edge-150m, batch: 8, timeout_s: 900}
  - port: answerer
    plugin: plain
    # The environment only needs the deep stage, but the pipeline refuses a second answerer
    # that nobody escalates to, so the primary names it.
    escalate_to: deep
    config: {base_url: "http://127.0.0.1:8082", model: "LFM3-1.7B", max_tokens: 400, max_hits: 8,
             max_hit_chars: 3200, max_context_chars: 12000, max_history_tokens: 1500}
  - port: answerer
    id: deep
    plugin: agent
    config:
      # Never called by the environment: the server only builds the pipeline to reach the store
      # and the two model servers. The key is a placeholder on purpose.
      base_url: "http://127.0.0.1:9"
      model: "unused"
      api_key: "unused"
      max_steps: 4
      max_tool_calls: 6
      search_k: 6
      max_tool_result_chars: 16000
      max_hit_chars: 2400
      search_candidates: 40
YAML
timeout 300 colabx -a "$ACC" put /tmp/deep-box.yaml /content/spec/deep-box.yaml --timeout 280 >/dev/null || exit 1

echo "== env server"
# Every package on the path: the registry finds plugins by entry point, and the eval package
# ships the `replay` OCR the spec names.
box "cd /content/labs && PYTHONPATH=\$(ls -d /content/packages/*/src | tr '\\n' ':') \
        setsid nohup python deep_env_server.py --spec /content/spec/deep-box.yaml \
        --token \"\$(cat /content/env.token)\" --host 127.0.0.1 --port $PORT \
        >/content/logs/env.log 2>&1 & echo '   started'" 300
health=$(box "for i in \$(seq 1 180); do curl -s -m 3 -o /dev/null http://127.0.0.1:$PORT/health \
        -H \"Authorization: Bearer \$(cat /content/env.token)\" && break; sleep 2; done
        curl -s -m 5 http://127.0.0.1:$PORT/health -H \"Authorization: Bearer \$(cat /content/env.token)\"" 600)
echo "   $health"
case "$health" in *'"ok":true'*|*'"ok": true'*) ;; *) echo "env server не отвечает" >&2; exit 1 ;; esac

echo "== live search"
started=$(date +%s)
answer=$(box "TOKEN=\$(cat /content/env.token)
        curl -s -m 300 -X POST http://127.0.0.1:$PORT/tool_call -H \"Authorization: Bearer \$TOKEN\" \
        -H 'Content-Type: application/json' \
        -d '{\"queries\": [\"На какой срок предоставлена настоящая лицензия?\"], \"seen_ids\": [], \"anchor\": \"\"}'" 400)
elapsed=$(( $(date +%s) - started ))
printf '   %ss\n' "$elapsed"
printf '   %s\n' "$(printf '%s' "$answer" | head -c 240)"
case "$answer" in *'"text"'*) echo "== среда поднята: http://127.0.0.1:$PORT на $ACC" ;; *)
    echo "поиск не вернул текст" >&2; exit 1 ;; esac
