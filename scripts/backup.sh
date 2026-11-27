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

if [ "$#" -gt 1 ]; then
  echo "usage: backup.sh [target-dir]" >&2
  exit 2
fi
set -a
# shellcheck disable=SC1091
[ -f .env ] && . ./.env
set +a
: "${OCRAG_ADMIN_PASSWORD:?set OCRAG_ADMIN_PASSWORD in .env (run scripts/db_roles.sql first)}"
for tool in docker pg_restore gzip tar awk mktemp ln chmod; do
  command -v "$tool" >/dev/null || { echo "missing required command: $tool" >&2; exit 1; }
done

# Archives contain private data. Existing directory permissions are not changed.
umask 077
TARGET="${1:-backups}"
case "$TARGET" in /*|./*|../*) ;; *) TARGET="./$TARGET" ;; esac
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$TARGET"
# Stage in the target filesystem so that publication via hard links is exclusive and
# cannot overwrite an earlier backup. A random suffix also separates runs in one second.
STAGING="$(mktemp -d "$TARGET/.ocrrag-$STAMP-XXXXXXXX")"
RUN_ID="${STAGING##*/}"
RUN_ID="${RUN_ID#.ocrrag-}"
DUMP="$TARGET/ocrrag-$RUN_ID.dump"
DATA="$TARGET/ocrrag-data-$RUN_ID.tgz"
PUBLISHED_DUMP=0
COMPLETE=0
cleanup() {
  # Only unlink our first published file if it is still the staged inode; never remove an
  # existing backup if publishing collided. SIGKILL/power loss may leave staging files.
  if [ "$COMPLETE" -eq 0 ] && [ "$PUBLISHED_DUMP" -eq 1 ] && [[ "$DUMP" -ef "$STAGING/dump" ]]; then
    rm -f "$DUMP"
  fi
  rm -f "$STAGING/dump" "$STAGING/data.tgz"
  rmdir "$STAGING"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "== Postgres (pg_dump as ocrrag_admin, custom format)"
docker compose -f docker-compose.yml exec -T -e OCRAG_ADMIN_PASSWORD db sh -c \
  'PGPASSWORD="$OCRAG_ADMIN_PASSWORD" pg_dump -U ocrrag_admin -d "${POSTGRES_DB:-ocrrag}" -Fc -n store -n state -n keys -n audit' \
  > "$STAGING/dump"

echo "== data volume (uploads, sessions, jobs, keys)"
# tar runs inside the api container, so no host-side access to the named volume is needed.
# Exclude cache/pages: it is a derived artifact.
docker compose -f docker-compose.yml exec -T api \
  tar --exclude='./cache' -czf - -C /app/data . \
  > "$STAGING/data.tgz"

# Mask inherited ACL permissions before publication, even on directories where the
# filesystem ignores umask in favor of a default ACL.
chmod 600 "$STAGING/dump" "$STAGING/data.tgz"
echo "== verifying archives"
pg_restore --list "$STAGING/dump" > /dev/null
gzip -t "$STAGING/data.tgz"
if ! tar -tzf "$STAGING/data.tgz" | awk 'END { if (NR == 0) exit 1 }'; then
  echo "data archive is invalid or has no entries" >&2
  exit 1
fi

# Both files are validated before publication. Link creation is atomic per file, not for
# the pair; operators must keep/check both files with the same run ID.
ln "$STAGING/dump" "$DUMP"
PUBLISHED_DUMP=1
ln "$STAGING/data.tgz" "$DATA"
COMPLETE=1

echo "backup written to $TARGET:"
printf '%s\n' "$DUMP" "$DATA"
echo "copy these OFF this machine (object storage, another host, rsync --delete)"
