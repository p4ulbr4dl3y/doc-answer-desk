#!/usr/bin/env bash
# Restore the ocrrag production stack from a backup made by scripts/backup.sh.
# DESTRUCTIVE: drops and recreates the public schema of the ocrrag database and
# replaces the data volume contents. Read docs/multi-node.md ("Бэкапы и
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
docker compose stop api web

echo "== restoring Postgres from $DUMP"
docker compose exec -T db \
  pg_restore -U "${POSTGRES_USER:-ocrrag}" -d "${POSTGRES_DB:-ocrrag}" \
  --clean --if-exists < "$DUMP"

echo "== restoring data volume from $DATA"
docker compose run --rm --no-deps -v "$PWD/$DATA:/tmp/restore.tgz:ro" api \
  sh -c 'rm -rf /app/data/uploads /app/data/sessions /app/data/jobs /app/data/keys.json && tar -xzf /tmp/restore.tgz -C /app/data'

echo "== starting the stack"
docker compose up -d
echo "restore complete; watch: docker compose logs -f api ; curl -fsS localhost:8000/readyz"
