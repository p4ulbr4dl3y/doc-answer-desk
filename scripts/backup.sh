#!/usr/bin/env bash
# Backup the ocrrag production stack: Postgres (index, canonical documents) and the
# local data volume (blobs, sessions, jobs journal). Page cache is NOT backed up on
# purpose — it is derived from the source hash and rebuilds itself.
#
#   scripts/backup.sh [target-dir]     # default: ./backups
#
# Schedule it with cron, e.g. daily at 03:00:
#   0 3 * * * cd /opt/ocrrag && scripts/backup.sh /var/backups/ocrrag >> /var/log/ocrrag-backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")/.."

set -a
# shellcheck disable=SC1091
[ -f .env ] && . ./.env
set +a

TARGET="${1:-backups}"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$TARGET"

echo "== Postgres (pg_dump, custom format)"
docker compose exec -T db \
  pg_dump -U "${POSTGRES_USER:-ocrrag}" -d "${POSTGRES_DB:-ocrrag}" -Fc \
  > "$TARGET/ocrrag-$STAMP.dump"

echo "== data volume (uploads, sessions, jobs, keys)"
# tar runs inside the api container, so no host-side access to the named volume is needed.
# Exclude cache/pages: it is a derived artifact.
docker compose exec -T api \
  tar --exclude='./cache' -czf - -C /app/data . \
  > "$TARGET/ocrrag-data-$STAMP.tgz"

echo "== verifying archives"
pg_restore --list "$TARGET/ocrrag-$STAMP.dump" > /dev/null
tar -tzf "$TARGET/ocrrag-data-$STAMP.tgz" > /dev/null

echo "backup written to $TARGET:"
ls -lh "$TARGET"/ocrrag-"$STAMP".dump "$TARGET"/ocrrag-data-"$STAMP".tgz
echo "copy these OFF this machine (object storage, another host, rsync --delete)"
