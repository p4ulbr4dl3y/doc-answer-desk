#!/usr/bin/env bash
# Restore the ocrrag production stack from a backup made by scripts/backup.sh.
# DESTRUCTIVE: replaces the Postgres schemas and the data volume contents. Bootstrap roles
# and schemas before restore; restore as ocrrag_admin, then reapply app ownership/grants.
# Read docs/multi-node.md ("Бэкапы и
# восстановление") before running this for real.
#
#   scripts/restore.sh backups/ocrrag-20261107-030000.dump backups/ocrrag-data-20261107-030000.tgz
set -euo pipefail
cd "$(dirname "$0")/.."

DUMP="${1:?usage: restore.sh <dump> <data.tgz>}"
DATA="${2:?usage: restore.sh <dump> <data.tgz>}"
[ -f "$DUMP" ] && [ -f "$DATA" ] || { echo "backup files not found" >&2; exit 1; }

set -a
# shellcheck disable=SC1091
[ -f .env ] && . ./.env
set +a

echo "== stopping api (db stays up)"
docker compose -f docker-compose.yml stop api web

: "${OCRAG_ADMIN_PASSWORD:?set OCRAG_ADMIN_PASSWORD in .env}"
: "${OCRAG_STORE_PASSWORD:?set OCRAG_STORE_PASSWORD in .env}"
: "${OCRAG_STATE_PASSWORD:?set OCRAG_STATE_PASSWORD in .env}"
: "${OCRAG_KEYS_PASSWORD:?set OCRAG_KEYS_PASSWORD in .env}"
: "${OCRAG_AUDIT_PASSWORD:?set OCRAG_AUDIT_PASSWORD in .env}"

echo "== bootstrapping roles and schemas before pg_restore"
docker compose -f docker-compose.yml exec -T \
  -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD -e OCRAG_STATE_PASSWORD \
  -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
  psql -U "${POSTGRES_USER:-ocrrag}" -d "${POSTGRES_DB:-ocrrag}" -v ON_ERROR_STOP=1 \
  < scripts/db_roles.sql

echo "== restoring Postgres as ocrrag_admin from $DUMP"
docker compose -f docker-compose.yml exec -T -e OCRAG_ADMIN_PASSWORD db sh -c \
  'PGPASSWORD="$OCRAG_ADMIN_PASSWORD" pg_restore -U ocrrag_admin -d "${POSTGRES_DB:-ocrrag}" --clean --if-exists --no-owner --no-privileges -n store -n state -n keys -n audit' \
  < "$DUMP"

echo "== reapplying the role boundary and schema ownership after restore"
docker compose -f docker-compose.yml exec -T \
  -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD -e OCRAG_STATE_PASSWORD \
  -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
  psql -U "${POSTGRES_USER:-ocrrag}" -d "${POSTGRES_DB:-ocrrag}" -v ON_ERROR_STOP=1 \
  < scripts/db_roles.sql

echo "== restoring data volume from $DATA"
docker compose -f docker-compose.yml run --rm --no-deps -v "$PWD/$DATA:/tmp/restore.tgz:ro" api \
  sh -c 'rm -rf /app/data/uploads /app/data/sessions /app/data/jobs /app/data/keys.json && tar -xzf /tmp/restore.tgz -C /app/data'

echo "== starting the stack"
docker compose -f docker-compose.yml up -d
echo "restore complete; watch: docker compose -f docker-compose.yml logs -f api ; curl -fsS localhost:8000/readyz"
