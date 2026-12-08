#!/usr/bin/env bash
set -uo pipefail
echo "=== fix ownership + clear caches ==="
chown -R kinobot:kinobot /srv/kinobot/bot
find /srv/kinobot/bot -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null
find /srv/kinobot/bot -name '*.pyc' -delete 2>/dev/null
echo "cleared"

echo
echo "=== ensure BOT_API_SECRET exists (bot -> backend calls) ==="
if ! grep -q '^BOT_API_SECRET=.\+' /srv/kinobot/.env; then
  SECRET=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
  if grep -q '^BOT_API_SECRET=' /srv/kinobot/.env; then
    sed -i "s|^BOT_API_SECRET=.*|BOT_API_SECRET=$SECRET|" /srv/kinobot/.env
  else
    echo "BOT_API_SECRET=$SECRET" >> /srv/kinobot/.env
  fi
  echo "BOT_API_SECRET generated"
else
  echo "BOT_API_SECRET already set"
fi
grep -c '^BOT_API_SECRET=.' /srv/kinobot/.env

echo
echo "=== restart bot via supervisor ==="
: > /var/log/kinobot/bot.err.log
supervisorctl restart kinobot-bot 2>&1
sleep 22
supervisorctl status kinobot-bot

echo
echo "=== bot log ==="
tail -14 /var/log/kinobot/bot.err.log

echo
echo "=== api log (must be unaffected) ==="
supervisorctl status kinobot-api
echo "health: $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/health)"
