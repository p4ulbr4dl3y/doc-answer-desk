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
if box 'pgrep -f "lfm3_sft[.]py" >/dev/null && echo training || echo free' 200 | grep -q training; then
    echo "на $ACC идёт обучение - среда и тренер не делят карту" >&2
    exit 1
fi

echo "== files"
tar czf /tmp/deep-env.tgz labs packages || exit 1
timeout 900 colabx -a "$ACC" sh 'mkdir -p /content/gguf /content/spec /content/logs' --timeout 880 >/dev/null || exit 1
timeout 1800 colabx -a "$ACC" put /tmp/deep-env.tgz /content/deep-env.tgz --timeout 1700 >/dev/null || exit 1
timeout 300 colabx -a "$ACC" put "$TOKEN_FILE" /content/env.token --timeout 280 >/dev/null || exit 1
printf '%s' "$HF_TOKEN" > /tmp/hf-token-env
timeout 300 colabx -a "$ACC" put /tmp/hf-token-env /content/.hf_token --timeout 280 >/dev/null || exit 1
rm -f /tmp/hf-token-env
timeout 900 colabx -a "$ACC" sh 'cd /content && rm -rf labs packages && tar xzf deep-env.tgz' --timeout 880 >/dev/null || exit 1

# The artefacts come from the hub, not from this machine: the home uplink pushes 600 MB in two
# minutes, while the LAN between the Mac and the serving box measured 23 KB/s - six hours for
# one gguf, which is how a "quick" transfer eats a night.
box 'export HF_TOKEN=$(cat /content/.hf_token 2>/dev/null)
     pip install -q "huggingface_hub[cli]" >/dev/null 2>&1
     hf download "$ARTEFACTS" --repo-type dataset --include "gguf/*" "pg/*" --local-dir /content/artefacts >/dev/null 2>&1
     ls /content/artefacts/gguf /content/artefacts/pg' 1800 || exit 1

echo "== llama.cpp"
timeout 1800 colabx -a "$ACC" env --llamacpp >/dev/null || exit 1
binary=$(box 'command -v llama-server || ls /content/*/build/bin/llama-server /content/llama.cpp*/llama-server 2>/dev/null | head -1' 300 | tail -1)
[ -n "$binary" ] || { echo "llama-server не найден" >&2; exit 1; }
echo "   $binary"

echo "== postgres + pgvector"
# pgvector is not in Ubuntu's repositories: the extension is built against the server's headers.
# Without the build the stand fails at CREATE EXTENSION, after everything else has been uploaded.
box 'export DEBIAN_FRONTEND=noninteractive
     apt-get -qq update >/dev/null 2>&1
     apt-get -qq install -y postgresql postgresql-server-dev-all build-essential >/dev/null 2>&1
     [ -d /content/pgvector ] || git clone -q --depth 1 --branch v0.8.0 https://github.com/pgvector/pgvector.git /content/pgvector
     cd /content/pgvector && make -s >/dev/null 2>&1 && make install >/dev/null 2>&1 && echo "   pgvector built"' 2400

box 'service postgresql start >/dev/null 2>&1
     su postgres -c "psql -tAc \"select 1 from pg_roles where rolname='\''ocrrag'\''\"" | grep -q 1 || \
        su postgres -c "psql -qc \"create role ocrrag login password '\''ocrrag'\'' superuser\"" >/dev/null
     su postgres -c "psql -tAc \"select 1 from pg_database where datname='\''ocrrag'\''\"" | grep -q 1 || \
        su postgres -c "createdb -O ocrrag ocrrag"
     echo "   db ready"' 600

box 'PGPASSWORD=ocrrag psql -h 127.0.0.1 -U ocrrag -d ocrrag -q -c "create extension if not exists vector"
     grep -v "^\\\\" /content/artefacts/pg/eval_chunks.sql | PGPASSWORD=ocrrag psql -h 127.0.0.1 -U ocrrag -d ocrrag -q
     gzip -dc /content/artefacts/pg/eval_chunks.csv.gz | PGPASSWORD=ocrrag psql -h 127.0.0.1 -U ocrrag -d ocrrag -q \
        -c "\\copy eval_chunks from stdin with (format csv)"
     printf "   rows "; PGPASSWORD=ocrrag psql -h 127.0.0.1 -U ocrrag -d ocrrag -tAc "select count(*) from eval_chunks"' 1800

echo "== servers"
# Same flags the deployed ones run with: the embedder needs the large physical batch for a table
# chunk, the reranker needs `--pooling rank`. Only `-ngl` differs - the deployed pair is CPU.
box "nohup $binary -m /content/artefacts/gguf/$EMBEDDER --embeddings -ngl 99 -c 8192 -b 8192 -ub 8192 -np 2 \
        --port 8098 --host 127.0.0.1 >/content/logs/embed.log 2>&1 & echo '   embedder started'" 120
box "nohup $binary -m /content/artefacts/gguf/$RERANKER --rerank --pooling rank -ngl 99 -c 16384 -b 8192 -ub 3072 -np 2 \
        --port 8200 --host 127.0.0.1 >/content/logs/rerank.log 2>&1 & echo '   reranker started'" 120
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
    config: {dsn: "postgresql://ocrrag:ocrrag@127.0.0.1:5432/ocrrag", dim: 1024, table: eval_chunks}
  - port: reranker
    plugin: llamacpp
    config: {base_url: "http://127.0.0.1:8200", model: ru-reranker-edge-150m, batch: 8, timeout_s: 900}
  - port: answerer
    plugin: plain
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
box "cd /content/labs && PYTHONPATH=/content/packages/core/src:/content/packages/lib-answer/src \
        nohup python deep_env_server.py --spec /content/spec/deep-box.yaml \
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
