#!/usr/bin/env bash
# Restore the ocrrag production stack from a backup made by scripts/backup.sh.
# DESTRUCTIVE: restores objects from the dump and overlays the data volume. It does not
# remove every pre-existing database object or data file. Use a verified clean target.
# Bootstrap roles and schemas before restore; restore as ocrrag_admin, then reapply grants.
# Read docs/multi-node.md ("Бэкапы и
# восстановление") before running this for real.
#
#   scripts/restore.sh backups/ocrrag-20261107-030000-EXAMPLE.dump backups/ocrrag-data-20261107-030000-EXAMPLE.tgz
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$#" -ne 2 ]; then
  echo "usage: restore.sh <dump> <data.tgz>" >&2
  exit 2
fi
DUMP="$1"
DATA="$2"
# Prefix bare relative paths so a leading dash cannot be treated as a utility option.
case "$DATA" in /*|./*|../*) ;; *) DATA="./$DATA" ;; esac
# Command substitution strips trailing newlines and Docker's bind syntax is textual.
case "$DATA$PWD" in
  *$'\n'*|*$'\r'*) echo "archive and repository paths cannot contain newlines" >&2; exit 1 ;;
esac
[ -f "$DUMP" ] && [ -r "$DUMP" ] && [ -f "$DATA" ] && [ -r "$DATA" ] || {
  echo "backup files must exist and be readable" >&2
  exit 1
}

set -a
# shellcheck disable=SC1091
[ -f .env ] && . ./.env
set +a

# Validate everything possible before stopping the running application. A successful
# preflight does not guarantee the subsequent destructive restore will succeed.
: "${OCRAG_ADMIN_PASSWORD:?set OCRAG_ADMIN_PASSWORD in .env}"
: "${OCRAG_STORE_PASSWORD:?set OCRAG_STORE_PASSWORD in .env}"
: "${OCRAG_STATE_PASSWORD:?set OCRAG_STATE_PASSWORD in .env}"
: "${OCRAG_KEYS_PASSWORD:?set OCRAG_KEYS_PASSWORD in .env}"
: "${OCRAG_AUDIT_PASSWORD:?set OCRAG_AUDIT_PASSWORD in .env}"

# Docker's -v syntax uses ':' as a separator. Reject ambiguous source paths rather than
# accidentally passing a different mount. Resolve only the parent, so spaces and symlinks
# in the filename are preserved. Relative paths are relative to the repository root.
DATA_ABS="$(cd -P -- "$(dirname "$DATA")" && printf '%s/%s' "$PWD" "$(basename "$DATA")")"
case "$DATA_ABS" in
  *:*) echo "data archive path cannot contain ':' (Docker volume syntax)" >&2; exit 1 ;;
esac

echo "== checking archives (only trusted backup files are supported)"
gzip -t "$DATA"
# GNU tar may return success for a short stream with no headers. A backup of /app/data
# always has at least the root entry; require one while consuming the whole listing.
if ! tar -tzf "$DATA" | awk 'END { if (NR == 0) exit 1 }'; then
  echo "data archive is invalid or has no entries" >&2
  exit 1
fi
# Read-only, offline TOC inspection inside the running DB container. This tests neither
# every dump payload nor the target DB and still permits failures during pg_restore.
docker compose -f docker-compose.yml exec -T db pg_restore --list < "$DUMP" > /dev/null

echo "== stopping api (db stays up; restore is destructive and is not an exact replacement)"
docker compose -f docker-compose.yml stop api web

: "${OCRAG_ADMIN_PASSWORD:?set OCRAG_ADMIN_PASSWORD in .env (run scripts/db_roles.sql first)}"
echo "== bootstrapping roles and schemas before pg_restore"
docker compose -f docker-compose.yml exec -T \
  -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD -e OCRAG_STATE_PASSWORD \
  -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
  psql -U "${POSTGRES_USER:-ocrrag}" -d "${POSTGRES_DB:-ocrrag}" -v ON_ERROR_STOP=1 \
  < scripts/db_roles.sql

echo "== restoring Postgres as ocrrag_admin from $DUMP"
docker compose -f docker-compose.yml exec -T -e OCRAG_ADMIN_PASSWORD db sh -c \
  'PGPASSWORD="$OCRAG_ADMIN_PASSWORD" pg_restore -U ocrrag_admin -d "${POSTGRES_DB:-ocrrag}" --exit-on-error --clean --if-exists --no-owner --no-privileges -n store -n state -n keys -n audit' \
  < "$DUMP"

echo "== reapplying the role boundary and schema ownership after restore"
docker compose -f docker-compose.yml exec -T \
  -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD -e OCRAG_STATE_PASSWORD \
  -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
  psql -U "${POSTGRES_USER:-ocrrag}" -d "${POSTGRES_DB:-ocrrag}" -v ON_ERROR_STOP=1 \
  < scripts/db_roles.sql

echo "== restoring data volume from $DATA"
docker compose -f docker-compose.yml run --rm --no-deps -v "$DATA_ABS:/tmp/restore.tgz:ro" api \
  sh -c 'rm -rf /app/data/uploads /app/data/sessions /app/data/jobs /app/data/keys.json && tar -xzf /tmp/restore.tgz -C /app/data'

echo "== starting the stack"
docker compose -f docker-compose.yml up -d
echo "restore complete; watch: docker compose -f docker-compose.yml logs -f api ; curl -fsS localhost:8000/readyz"
