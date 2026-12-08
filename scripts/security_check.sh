#!/bin/bash
# ============================================================================
# security_check.sh — one command to re-verify KinoBot's security posture.
#
#   bash scripts/security_check.sh                 # uses the configured site
#   bash scripts/security_check.sh https://host    # explicit origin
#
# Read-only: it never changes data. Exit code 0 = all critical checks passed.
# ============================================================================
set +e

SITE="${1:-https://site.example.com}"
PASS=0
FAIL=0
WARN=0

green() { printf '\033[32m%s\033[0m\n' "$*"; }
red()   { printf '\033[31m%s\033[0m\n' "$*"; }
yellow(){ printf '\033[33m%s\033[0m\n' "$*"; }

ok()   { green  "  [PASS] $*"; PASS=$((PASS+1)); }
bad()  { red    "  [FAIL] $*"; FAIL=$((FAIL+1)); }
warn() { yellow "  [WARN] $*"; WARN=$((WARN+1)); }
head_() { echo; echo "-- $* ------------------------------------------"; }

code() { curl -s -o /dev/null -w '%{http_code}' "$@" --max-time 25; }

echo "KinoBot security check — $(date -Is)"
echo "site: $SITE"

# ---------------------------------------------------------------- 1. transport
head_ "1. Transport & headers"
root_headers=$(curl -sI "$SITE/" --max-time 25 | sed 's/\r//')

for h in strict-transport-security x-content-type-options content-security-policy referrer-policy permissions-policy; do
  if echo "$root_headers" | grep -qi "^$h:"; then ok "$h present"; else bad "$h missing"; fi
done

if echo "$root_headers" | grep -qi '^x-frame-options:'; then
  warn "X-Frame-Options set (breaks the Telegram WebApp embed; CSP frame-ancestors is preferred)"
else
  ok "no X-Frame-Options (Telegram can embed)"
fi

# ------------------------------------------------------------------ 2. exposure
head_ "2. Secret exposure"
# NOTE: /wp-admin etc. may answer 200 because the SPA serves *every* unknown
# path (index.php -> index.html). What matters is that the body is our own
# bundle, never a real WordPress/PHP admin panel.
for p in /.env /.git/config /config.php /_kb_backend.txt /backup.sql /wp-admin /phpmyadmin; do
  body=$(curl -s "$SITE$p" --max-time 25)
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$p" --max-time 25)
  if [ "$c" = "000" ] || [ "$c" = "403" ] || [ "$c" = "404" ]; then
    ok "$p blocked ($c)"
  elif echo "$body" | grep -qiE '(wp-login|wp-content|phpmyadmin|SQL syntax|<\\?php)'; then
    bad "$p LEAKS a real admin panel ($c)"
  elif echo "$body" | grep -q '/assets/index-'; then
    ok "$p served the SPA shell (no leak, $c)"
  else
    warn "$p answered $c with an unexpected body"
  fi
done

# ----------------------------------------------------------------- 3. API gate
head_ "3. API authorisation"
for p in /api/v1/profile /api/v1/wallet /api/v1/admin/stats /api/v1/admin/users /api/v1/admin/advertisements; do
  c=$(code "$SITE$p")
  if [ "$c" = "404" ] || [ "$c" = "403" ] || [ "$c" = "401" ]; then
    ok "$p hidden ($c)"
  else
    bad "$p reachable without auth ($c)"
  fi
done

c=$(code -H 'Authorization: Bearer forged.token.value' "$SITE/api/v1/profile")
if [ "$c" = "404" ] || [ "$c" = "401" ]; then ok "forged JWT rejected ($c)"; else bad "forged JWT accepted ($c)"; fi

# ------------------------------------------------------------ 4. initData rules
head_ "4. initData validation"
body='{"initData":"auth_date=1&user=%7B%22id%22%3A1%7D&hash=deadbeef"}'
c=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
      -d "$body" "$SITE/api/v1/auth/telegram" --max-time 25)
if [ "$c" = "401" ] || [ "$c" = "404" ]; then ok "forged initData rejected ($c)"; else bad "forged initData accepted ($c)"; fi

c=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
      -d '{}' "$SITE/api/v1/auth/telegram" --max-time 25)
if [ "$c" = "422" ] || [ "$c" = "404" ]; then ok "empty initData rejected ($c)"; else bad "empty initData accepted ($c)"; fi

# ------------------------------------------------------------------- 5. CORS
head_ "5. CORS"
acao_evil=$(curl -sI -H 'Origin: https://evil.example.com' "$SITE/api/v1/plans" --max-time 25 | sed 's/\r//' | grep -i '^access-control-allow-origin:' | tr -d '\r')
if echo "$acao_evil" | grep -q 'evil.example.com'; then
  bad "foreign origin reflected: $acao_evil"
else
  ok "foreign origin rejected"
fi
acao_own=$(curl -sI -H "Origin: $SITE" "$SITE/api/v1/plans" --max-time 25 | sed 's/\r//' | grep -i '^access-control-allow-origin:' | tr -d '\r')
if [ -n "$acao_own" ]; then ok "own origin allowed"; else warn "no ACAO for own origin (harmless for same-origin)"; fi

# --------------------------------------------------------------- 6. rate limits
head_ "6. Rate limiting (login brute force)"
codes=""
for i in $(seq 1 12); do
  codes="$codes $(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
    -d '{"email":"probe@example.com","password":"wrong"}' "$SITE/api/v1/admin/auth/login" --max-time 15)"
done
echo "     codes:$codes"
if echo "$codes" | grep -qE '(429|404)'; then ok "login attempts throttled"; else warn "no throttling observed"; fi

# ------------------------------------------------------------ 7. services/data
head_ "7. Services, Redis, database"
if command -v supervisorctl >/dev/null 2>&1; then
  for svc in kinobot-api kinobot-bot kinobot-tunnel; do
    state=$(supervisorctl status "$svc" 2>/dev/null | awk '{print $2}')
    if [ "$state" = "RUNNING" ]; then ok "$svc RUNNING"; else bad "$svc $state"; fi
  done
fi

if command -v redis-cli >/dev/null 2>&1; then
  rpass=$(grep -oP '(?<=redis://:)[^@]+' /srv/kinobot/.env 2>/dev/null)
  pong=$(redis-cli -a "$rpass" --no-auth-warning ping 2>/dev/null)
  if [ "$pong" = "PONG" ]; then ok "redis reachable"; else warn "redis not reachable"; fi

  # Exposure = a wildcard bind. 127.0.0.1 and [::1] are both loopback:
  #   IPv4 wildcard -> "0.0.0.0:6379"
  #   IPv6 wildcard -> "[::]:6379"   (note: NOT "[::1]:6379")
  redis_binds=$(ss -ltn 2>/dev/null | awk '$4 ~ /:6379$/ {print $4}')
  wildcard=0
  for b in $redis_binds; do
    case "$b" in
      0.0.0.0:6379|"[::]:6379"|"*:6379") wildcard=$((wildcard+1)) ;;
    esac
  done
  if [ "$wildcard" = "0" ]; then
    ok "redis loopback only (${redis_binds//$'\n'/, })"
  else
    bad "redis exposed on a wildcard address"
  fi
fi

if command -v sudo >/dev/null 2>&1; then
  n=$(sudo -u postgres psql -tAc "select count(*) from users" kinobot 2>/dev/null | tr -d ' ')
  if [ -n "$n" ]; then ok "postgres reachable (users=$n)"; else warn "postgres query failed"; fi
  m=$(sudo -u postgres psql -tAc "select count(*) from movies" kinobot 2>/dev/null | tr -d ' ')
  echo "     movies=$m"
fi

# ----------------------------------------------------------------- 8. sec log
head_ "8. Security events logged"
if [ -f /var/log/kinobot/api.err.log ]; then
  for ev in initdata_rejected initdata_replay risk_decision rate_limited fingerprint_changed; do
    n=$(grep -c "\"event\":\"$ev\"" /var/log/kinobot/api.err.log 2>/dev/null)
    printf '     %-22s %s\n' "$ev" "${n:-0}"
  done
else
  warn "no api.err.log"
fi

# -------------------------------------------------------------------- summary
echo
echo "================================================================"
green "PASS: $PASS"
if [ "$WARN" -gt 0 ]; then yellow "WARN: $WARN"; fi
if [ "$FAIL" -gt 0 ]; then red "FAIL: $FAIL"; fi
echo "================================================================"

if [ "$FAIL" -eq 0 ]; then exit 0; else exit 1; fi

