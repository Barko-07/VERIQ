# VERIQ backup and disaster recovery

> Audience: whoever runs the VERIQ server for Anjir Pay. Written 2026-12-04 (audit T5).
> Scripts: `deploy/backup/backup.sh`, `deploy/backup/restore.sh`.

## What must survive

| Item | Where | If it is lost |
|---|---|---|
| **`VERIQ_MASTER_KEY`** | `deploy/.env` | **Every stored image, phone number and document result becomes unreadable forever.** Backups can't help. |
| Other keys (`VERIQ_TOKEN_SECRET`, `VERIQ_OTP_KEY`, `VERIQ_API_KEY_PEPPER`) | `deploy/.env` | Pepper: every API key stops working and document-reuse detection starts from zero. The token and OTP keys only log users out. |
| Postgres | Docker volume `pgdata` | Sessions, decisions, the audit log and tenant keys. |
| Image store | Docker volume `storage` | Document photos and selfies, already encrypted by the app. |
| Backup key | `/etc/veriq/backup.key` | Old backups can't be opened. |

## Targets

These are proposals; agree them with Anjir Pay.

| | Target |
|---|---|
| **RPO** (data you may lose) | 24 hours: a nightly backup. Move to WAL archiving if that is too much. |
| **RTO** (time to be back up) | 4 hours on a prepared spare machine. |

## Setup, once

1. **Create the backup key** (not the master key):
   ```sh
   sudo install -d -m 700 /etc/veriq
   sudo sh -c 'head -c 48 /dev/urandom | base64 > /etc/veriq/backup.key && chmod 400 /etc/veriq/backup.key'
   ```
2. **Store the keys offline in two places**, for example two sealed envelopes held by two different people at Anjir Pay, or an HSM/KMS later (audit T6). Store:
   - `VERIQ_MASTER_KEY` and the other three VERIQ keys;
   - the backup key;
   - both Postgres passwords.
3. **Prepare a second location inside Uzbekistan** (the data must stay in the country). Create an SSH key for `scp` that may write only to the backup folder.
4. **Schedule the backup** (root crontab):
   ```
   15 2 * * *  BACKUP_REMOTE=backup@<host>:/srv/veriq /opt/veriq/deploy/backup/backup.sh >> /var/log/veriq-backup.log 2>&1
   ```
5. **Alert on failure.** Check the log every morning, or wire it to monitoring. A backup that silently fails is the usual way data is lost.

## Restore

Practise this every quarter on a spare machine. Write down the time it took.

1. Install Docker and copy the repository. Put the **original** `deploy/.env` in place: the same `VERIQ_MASTER_KEY` is mandatory.
2. `cd deploy && docker compose up -d db`, then wait for it to start.
3. `sudo BACKUP_KEY_FILE=/etc/veriq/backup.key backup/restore.sh /path/veriq-<timestamp>.tar.enc`
   - It checks the file's SHA-256, decrypts it, checks each part against the manifest, and asks you to type `restore`.
   - Then it restores the database, re-applies the app role's privileges (`migrate`), restores the images and starts everything.
4. Check:
   - `docker compose exec api python -m veriq.cli verify-audit` prints `audit chain OK`. This also proves the master key is the right one.
   - The session count matches `sessions=` in the manifest.
   - Open one recent session in the console and confirm its photos load.

## Rules

- **Retention also applies to backups.** Backups hold personal data. Keep them only as long as the retention policy (V9) allows; the script deletes local copies after `KEEP_DAYS` (default 14). Apply the same limit on the remote host.
- **A restore brings back data that was deleted after the backup was taken**, including erasure requests (`DELETE …/data`). After a restore, re-run any erasures made since the backup date. Keep a log of erasure requests for this.
- **Never put the master key or the backup key in git, in chat, or next to the backups.**

## Status

The encryption, checksum and wrong-key steps were tested locally. **The full backup → restore cycle has not been run yet**: the Docker daemon was not available while writing this. Run the quarterly drill once before launch and note the result here.
