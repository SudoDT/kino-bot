#!/usr/bin/env bash
# ==========================================================================
# KinoBot — first-time server setup (Ubuntu 22.04/24.04 LTS)
# Run as root:  bash deploy/setup.sh
# ==========================================================================
set -euo pipefail

APP_DIR="${APP_DIR:-/srv/kinobot}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Installing system packages"
apt-get update
apt-get install -y --no-install-recommends \
  python3.12 python3.12-venv python3-pip \
  postgresql postgresql-contrib redis-server \
  nginx ffmpeg certbot python3-certbot-nginx \
  git curl rsync ufw

echo "==> Creating service user and directories"
id -u kinobot &>/dev/null || useradd --system --create-home --shell /bin/bash kinobot
mkdir -p "$APP_DIR" "$APP_DIR/storage" "$APP_DIR/backups"
rsync -a --delete \
  --exclude '.git' --exclude 'node_modules' --exclude '__pycache__' --exclude '.env' \
  "$REPO_DIR"/ "$APP_DIR"/

mkdir -p "$APP_DIR"/storage/{movies,series,posters,advertisements,thumbnails,temp,receipts,hls}
chown -R kinobot:kinobot "$APP_DIR"

echo "==> Python virtual environment"
python3.12 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip wheel
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/backend/requirements.txt"
chown -R kinobot:kinobot "$APP_DIR/venv"

if [[ ! -f "$APP_DIR/.env" ]]; then
  echo "==> Creating .env from .env.example (EDIT IT BEFORE STARTING!)"
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
  chown kinobot:kinobot "$APP_DIR/.env"
  echo "    !! Fill in SECRET_KEY, BOT_TOKEN, DATABASE_URL and FIRST_ADMIN_PASSWORD"
fi

echo "==> PostgreSQL database"
DB_PASS="$(openssl rand -hex 16)"
sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='kinobot'" | grep -q 1 || \
  sudo -u postgres psql -c "CREATE ROLE kinobot LOGIN PASSWORD '$DB_PASS';"
sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='kinobot'" | grep -q 1 || \
  sudo -u postgres psql -c "CREATE DATABASE kinobot OWNER kinobot;"
echo "    DB password (put it into DATABASE_URL): $DB_PASS"

echo "==> Frontend build"
if command -v node &>/dev/null; then
  ( cd "$APP_DIR/frontend" && npm ci && npm run build )
  mkdir -p /var/www/kinobot/frontend
  rsync -a --delete "$APP_DIR/frontend/dist/" /var/www/kinobot/frontend/dist/
else
  echo "    !! Node.js is not installed. Install Node 20+ and run: cd frontend && npm ci && npm run build"
fi

echo "==> systemd units"
cp "$APP_DIR/deploy/systemd/kinobot-api.service" /etc/systemd/system/
cp "$APP_DIR/deploy/systemd/kinobot-bot.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable kinobot-api kinobot-bot

echo "==> nginx"
cp "$APP_DIR/deploy/nginx/kinobot.conf" /etc/nginx/sites-available/kinobot.conf
ln -sf /etc/nginx/sites-available/kinobot.conf /etc/nginx/sites-enabled/kinobot.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx

echo "==> Firewall"
ufw allow OpenSSH
ufw allow 'Nginx Full'
ufw --force enable

cat <<'NEXT'

==========================================================================
Setup finished. Next steps:

1) Edit /srv/kinobot/.env  (SECRET_KEY, BOT_TOKEN, DATABASE_URL, WEBAPP_URL,
   ALLOWED_ORIGINS, FIRST_ADMIN_PASSWORD)
2) Create the schema and seed defaults:
     cd /srv/kinobot/backend
     sudo -u kinobot /srv/kinobot/venv/bin/python -m app.seed
3) Start the services:
     systemctl start kinobot-api kinobot-bot
     systemctl status kinobot-api --no-pager
4) Issue the TLS certificate:
     certbot --nginx -d kinobot.example.com -d www.kinobot.example.com
5) Set the Telegram WebApp URL to https://kinobot.example.com via BotFather (/setmenubutton).
==========================================================================
NEXT
