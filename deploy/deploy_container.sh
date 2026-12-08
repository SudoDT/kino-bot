#!/usr/bin/env bash
# KinoBot deploy (systemd-less container: supervisor + nginx)
set -uo pipefail

APP_DIR=/srv/kinobot
LOG_DIR=/var/log/kinobot
PY=python3.12

step() { echo; echo "=== $* ==="; }

step "[1/8] system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq 2>/dev/null
apt-get install -y -qq --no-install-recommends nginx postgresql redis-server supervisor ffmpeg python3.12-venv python3-pip build-essential libpq-dev curl ca-certificates >/dev/null 2>&1
for b in nginx psql redis-server supervisord ffmpeg; do
  printf '%-12s %s\n' "$b" "$(command -v $b >/dev/null 2>&1 && echo yes || echo NO)"
done

step "[2/8] directories"
id -u kinobot >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash kinobot
mkdir -p "$LOG_DIR" "$APP_DIR/backups"
mkdir -p "$APP_DIR/storage/movies" "$APP_DIR/storage/series" "$APP_DIR/storage/posters" \
         "$APP_DIR/storage/advertisements" "$APP_DIR/storage/thumbnails" "$APP_DIR/storage/temp" \
         "$APP_DIR/storage/receipts" "$APP_DIR/storage/hls"

step "[3/8] python venv"
[ -d "$APP_DIR/venv" ] || $PY -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade pip wheel 2>&1 | tail -1
"$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/backend/requirements.txt" 2>&1 | tail -3
"$APP_DIR/venv/bin/python" -V
