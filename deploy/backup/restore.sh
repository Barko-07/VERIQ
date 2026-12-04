#!/bin/sh
# VERIQ restore (audit T5). Restores a backup made by backup.sh into THIS deploy/ stack.
#
#   deploy/backup/restore.sh /var/backups/veriq/veriq-20261204T021500Z.tar.enc
#
# DESTRUCTIVE: replaces the database and the image store. It asks for confirmation unless
# RESTORE_YES=1. Practise it on a spare machine every quarter (docs/BACKUP_AND_RECOVERY.md).
set -eu

cd "$(dirname "$0")/.."
file=${1:?usage: restore.sh <backup.tar.enc>}
: "${BACKUP_KEY_FILE:=/etc/veriq/backup.key}"

if [ -f "$file.sha256" ]; then
  (cd "$(dirname "$file")" && sha256sum -c "$(basename "$file").sha256")
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
umask 077
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass "file:$BACKUP_KEY_FILE" -in "$file" | tar -C "$work" -xf -
(cd "$work" && grep -E '[ *](db.dump|storage.tar)$' MANIFEST | sha256sum -c -)
echo "--- backup manifest"; cat "$work/MANIFEST"

if [ "${RESTORE_YES:-}" != "1" ]; then
  printf 'This REPLACES the current database and images. Type "restore" to continue: '
  read -r answer
  [ "$answer" = "restore" ] || { echo "aborted"; exit 1; }
fi

docker compose stop api worker
docker compose up -d db
until docker compose exec -T db pg_isready -U veriq >/dev/null 2>&1; do sleep 1; done

# Database: drop and recreate objects from the dump, as the schema owner.
docker compose exec -T db pg_restore -U veriq -d veriq --clean --if-exists --no-owner < "$work/db.dump"
# Re-apply the app role's privileges (the dump is taken --no-owner, grants may differ).
docker compose run --rm migrate alembic upgrade head

# Images: replace the volume's contents.
docker compose run --rm --no-deps --entrypoint sh -v "$work:/restore:ro" api \
  -c 'rm -rf /data/storage/* && tar -C /data -xf /restore/storage.tar'

docker compose up -d
echo "--- restored. Check:"
echo "  docker compose exec db psql -U veriq -d veriq -tAc 'SELECT count(*) FROM verification_sessions'"
echo "  docker compose exec api python -m veriq.cli verify-audit"
