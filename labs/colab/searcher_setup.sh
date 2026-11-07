#!/usr/bin/env bash
# One-time Colab setup for the searcher collection: postgres + v2 metal index + python env.
#
# The index identity is a *configuration hash*, DSN included. The restored rows are addressed
# as `postgresql://yegor@127.0.0.1:5432/ocrrag`; a different user or port derives a different
# namespace and every query returns an empty window. That is why this script creates the role
# `yegor` and uses trust auth rather than inventing a convenient DSN.
set -euo pipefail

SQL=${SQL:-/content/v2-metal.sql.gz}
DB=${DB:-ocrrag}
SUFFIX=${SUFFIX:-ba85939c}
ROOT=${ROOT:-/content/ocrrag}
HF_REPO=${HF_REPO:-p4ulbr4dl3y/ocrrag-deep-env}
HF_TOKEN_FILE=${HF_TOKEN_FILE:-/content/.hf_token}

echo "[1/5] packages"
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update >/dev/null 2>&1
apt-get -qq install -y postgresql postgresql-contrib postgresql-server-dev-all \
    build-essential git gzip >/dev/null 2>&1

if [ ! -s "$SQL" ]; then
  echo "[1b/5] v2 dump from HF"
  HF_TOKEN=$(cat "$HF_TOKEN_FILE") python3 - <<PY
import os
from huggingface_hub import hf_hub_download
path = hf_hub_download(
    repo_id=os.environ.get("HF_REPO", "${HF_REPO}"),
    filename="v2/v2-metal.sql.gz",
    repo_type="dataset",
    token=os.environ["HF_TOKEN"],
    local_dir="/content/artefacts",
)
print(path)
PY
  SQL=/content/artefacts/v2/v2-metal.sql.gz
fi

echo "[2/5] postgres + pgvector"
PGVER=$(ls /etc/postgresql | sort -V | tail -1)
pg_ctlcluster "$PGVER" main start 2>/dev/null || service postgresql start

if ! su postgres -c "psql -Atc \"select 1 from pg_available_extensions where name='vector'\"" | grep -q 1; then
  rm -rf /tmp/pgvector
  git clone -q --depth 1 --branch v0.8.0 https://github.com/pgvector/pgvector.git /tmp/pgvector
  make -C /tmp/pgvector -j"$(nproc)" >/dev/null
  make -C /tmp/pgvector install >/dev/null
fi

su postgres -c "psql -Atc \"select 1 from pg_roles where rolname='yegor'\"" | grep -q 1 || \
  su postgres -c "psql -qc \"create role yegor login superuser\""
su postgres -c "psql -Atc \"select 1 from pg_database where datname='${DB}'\"" | grep -q 1 || \
  su postgres -c "createdb -O yegor ${DB}"

HBA="/etc/postgresql/${PGVER}/main/pg_hba.conf"
if ! head -5 "$HBA" | grep -q 'host all all 127.0.0.1/32 trust'; then
  cp "$HBA" "${HBA}.bak"
  printf 'host all all 127.0.0.1/32 trust\nhost all all ::1/128 trust\n' | cat - "$HBA" > "${HBA}.new"
  mv "${HBA}.new" "$HBA"
fi
pg_ctlcluster "$PGVER" main reload

echo "[3/5] restore v2 index"
psql -h 127.0.0.1 -U yegor -d "${DB}" -q -c 'create extension if not exists vector'
psql -h 127.0.0.1 -U yegor -d "${DB}" -q \
  -c 'drop table if exists metal_chunks cascade; drop table if exists metal_chunks_documents cascade;'
gzip -dc "${SQL}" | sed '/^SET transaction_timeout = 0;$/d' | \
  psql -h 127.0.0.1 -U yegor -d "${DB}" --set ON_ERROR_STOP=1 -q >/dev/null
psql -h 127.0.0.1 -U yegor -d "${DB}" -Atc \
  "select 'chunks=' || count(*) from metal_chunks where right(ns, 8) = '${SUFFIX}'"
psql -h 127.0.0.1 -U yegor -d "${DB}" -Atc \
  "select 'documents=' || count(*) from metal_chunks_documents where right(ns, 8) = '${SUFFIX}'"

echo "[4/5] python env"
cd "$ROOT"
python3 -m pip install -q uv
uv sync --all-packages --frozen --no-dev >/dev/null
"${ROOT}/.venv/bin/python" - <<'PY'
import httpx, ocrrag_core, psycopg, pydantic
print("imports ok")
PY

echo "[5/5] render deps"
uv pip install --python "${ROOT}/.venv/bin/python" -q jinja2 tokenizers transformers
echo "setup done"
