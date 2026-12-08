#!/usr/bin/env bash
# ==========================================================================
# KinoBot — update an existing installation (git pull + migrate + restart)
# Run as root:  bash deploy/update.sh
# ==========================================================================
set -euo pipefail

APP_DIR="${APP_DIR:-/srv/kinobot}"

cd "$APP_DIR"

echo "==> Backing up the database"
bash "$APP_DIR/scripts/backup.sh"

echo "==> Pulling the latest code"
sudo -u kinobot git pull --ff-only

echo "==> Python dependencies"
sudo -u kinobot "$APP_DIR/venv/bin/pip" install -r backend/requirements.txt

echo "==> Database migrations"
cd "$APP_DIR/backend"
sudo -u kinobot "$APP_DIR/venv/bin/alembic" upgrade head || echo "    (alembic not initialised yet)"

echo "==> Frontend build"
if command -v node &>/dev/null; then
  ( cd "$APP_DIR/frontend" && npm ci && npm run build )
  rsync -a --delete "$APP_DIR/frontend/dist/" /var/www/kinobot/frontend/dist/
fi

echo "==> Restarting services"
systemctl restart kinobot-api
systemctl restart kinobot-bot
systemctl reload nginx

echo "==> Health check"
sleep 3
curl -fsS http://127.0.0.1:8000/health && echo " <- OK"
