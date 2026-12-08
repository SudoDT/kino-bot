#!/usr/bin/env bash
# ==========================================================================
# KinoBot — PostgreSQL + storage backup
# Cron: 0 3 * * * /srv/kinobot/scripts/backup.sh >> /var/log/kinobot-backup.log 2>&1
# ==========================================================================
set -euo pipefail

APP_DIR="${APP_DIR:-/srv/kinobot}"
BACKUP_DIR="${BACKUP_DIR:-$APP_DIR/backups}"
DB_NAME="${DB_NAME:-kinobot}"
DB_USER="${DB_USER:-kinobot}"
KEEP_DAYS="${KEEP_DAYS:-14}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"

echo "[$(date '+%F %T')] Dumping database $DB_NAME"
sudo -u postgres pg_dump -Fc "$DB_NAME" > "$BACKUP_DIR/db_${STAMP}.dump"

echo "[$(date '+%F %T')] Archiving storage (posters, receipts, hls playlists)"
tar -czf "$BACKUP_DIR/storage_${STAMP}.tar.gz" \
  -C "$APP_DIR/storage" \
  --exclude 'temp/*' --exclude 'hls/*' \
  posters receipts magazines 2>/dev/null || \
tar -czf "$BACKUP_DIR/storage_${STAMP}.tar.gz" -C "$APP_DIR/storage" --exclude 'temp/*' --exclude 'hls/*' .

echo "[$(date '+%F %T')] Removing backups older than $KEEP_DAYS days"
find "$BACKUP_DIR" -type f -name 'db_*.dump' -mtime "+$KEEP_DAYS" -delete
find "$BACKUP_DIR" -type f -name 'storage_*.tar.gz' -mtime "+$KEEP_DAYS" -delete

echo "[$(date '+%F %T')] Done: $BACKUP_DIR/db_${STAMP}.dump"
