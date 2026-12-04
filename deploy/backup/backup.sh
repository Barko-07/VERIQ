#!/bin/sh
# VERIQ backup (audit T5). Run on the server from cron, e.g. nightly:
#   15 2 * * *  /opt/veriq/deploy/backup/backup.sh >> /var/log/veriq-backup.log 2>&1
#
# Produces one encrypted file per run in $BACKUP_DIR:
#   veriq-<UTC timestamp>.tar.enc = Postgres dump + the encrypted image store
# then copies it off the server (BACKUP_REMOTE) and keeps $KEEP_DAYS days locally.
#
# Images are already AES-GCM encrypted by the app; the dump holds the wrapped tenant keys and
# PII ciphertext, plus plaintext metadata, so the whole archive is encrypted again with a key
# that is NOT VERIQ_MASTER_KEY. Without VERIQ_MASTER_KEY a restore yields unreadable data:
# store it separately (see docs/BACKUP_AND_RECOVERY.md).
set -eu

cd "$(dirname "$0")/.."                       # deploy/
: "${BACKUP_DIR:=/var/backups/veriq}"
: "${BACKUP_KEY_FILE:=/etc/veriq/backup.key}"  # 32+ random bytes, root-only, never in git
: "${KEEP_DAYS:=14}"
: "${BACKUP_REMOTE:=}"                         # e.g. backup@10.0.0.20:/srv/veriq (inside Uzbekistan)

[ -r "$BACKUP_KEY_FILE" ] || { echo "missing $BACKUP_KEY_FILE" >&2; exit 1; }
umask 077
mkdir -p "$BACKUP_DIR"
ts=$(date -u +%Y%m%dT%H%M%SZ)
work=$(mktemp -d "$BACKUP_DIR/.work-$ts-XXXX")
trap 'rm -rf "$work"' EXIT

# 1. Database: consistent snapshot in custom format (pg_restore can restore selectively).
docker compose exec -T db pg_dump -U veriq -d veriq --format=custom --no-owner > "$work/db.dump"
[ -s "$work/db.dump" ] || { echo "empty database dump" >&2; exit 1; }

# 2. Image store (already encrypted blobs), read from the api container's volume.
docker compose exec -T api tar -C /data -cf - storage > "$work/storage.tar"

# 3. Manifest: what this backup is, to check a restore against.
{
  echo "created_utc=$ts"
  echo "alembic_head=$(docker compose exec -T db psql -U veriq -d veriq -tAc 'SELECT version_num FROM alembic_version')"
  echo "sessions=$(docker compose exec -T db psql -U veriq -d veriq -tAc 'SELECT count(*) FROM verification_sessions')"
  echo "artifacts_live=$(docker compose exec -T db psql -U veriq -d veriq -tAc 'SELECT count(*) FROM artifacts WHERE deleted_at IS NULL')"
  (cd "$work" && sha256sum db.dump storage.tar)
} > "$work/MANIFEST"

# 4. One archive, encrypted (AES-256, PBKDF2) with the backup key.
out="$BACKUP_DIR/veriq-$ts.tar.enc"
tar -C "$work" -cf - MANIFEST db.dump storage.tar \
  | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass "file:$BACKUP_KEY_FILE" -out "$out.part"
mv "$out.part" "$out"
sha256sum "$out" > "$out.sha256"

# 5. Off the server. A backup that only lives next to the data is not a backup.
if [ -n "$BACKUP_REMOTE" ]; then
  scp -q -o BatchMode=yes "$out" "$out.sha256" "$BACKUP_REMOTE/"
else
  echo "WARNING: BACKUP_REMOTE not set; backup stays on this server only" >&2
fi

# 6. Local retention. Old backups also hold personal data: don't keep them longer than needed.
find "$BACKUP_DIR" -maxdepth 1 -name 'veriq-*.tar.enc*' -mtime +"$KEEP_DAYS" -delete

echo "backup ok: $out ($(du -h "$out" | cut -f1))"
