# Security Policy

## Supported versions

| Version | Supported |
| ------- | --------- |
| `main`  | ✅        |

Only the latest commit on `main` receives security fixes.

---

## Reporting a vulnerability

**Do not open a public issue for a security problem.**

Please use GitHub's private reporting channel:

1. Go to the **Security** tab of this repository.
2. Click **Report a vulnerability**.
3. Describe the issue, the affected file or endpoint, and the steps to
   reproduce it.

You can expect an initial response within **5 working days**. If the report is
valid we will publish a fix and credit you in the release notes, unless you ask
to stay anonymous.

Please do **not** run automated scanners against infrastructure you do not own.
This repository is source code only — it ships no live service.

---

## What this repository deliberately does not contain

The published tree is a **sanitised snapshot**. The following categories were
removed before publication and must never be added back:

| Category | Examples |
| --- | --- |
| Credentials | SSH passwords, database passwords, panel logins, FTP accounts |
| Tokens | Bot tokens, JWT signing keys, Fernet keys, API secrets |
| Infrastructure | Real hostnames, public IP addresses, container IDs |
| User data | Databases, uploaded media, payment receipts, log files |
| Ops scripts | One-off scripts bound to a single hosting account |

Every credential-shaped value that remains in the tree is an explicit
placeholder: `fakelogin`, `fakeparol`, `FAKE_*_REPLACE_ME`,
`*.example.com`, or an RFC 5737 documentation IP (`192.0.2.0/24`,
`198.51.100.0/24`, `203.0.113.0/24`).

---

## Operating this project safely

If you deploy KinoBot yourself, these are the non-negotiable steps.

### 1. Generate every secret yourself

```bash
python scripts/gen_secrets.py          # SECRET_KEY, FERNET_KEY,
                                       # LINK_SIGNING_KEY, MEDIA_SIGNING_KEY
```

```bash
php -r "echo bin2hex(random_bytes(32));"                       # PHP app_key
php -r "echo password_hash('…', PASSWORD_BCRYPT, ['cost'=>12]);" # admin hash
```

Never reuse a value you found in a tutorial, an issue, or this file.

### 2. Get a fresh bot token

Talk to [@BotFather](https://t.me/BotFather) and issue a token for **your own**
bot. The token in `.env.example` is a placeholder and is rejected by Telegram.

### 3. Keep `.env` and `config.php` out of version control

`.gitignore` already covers them. Verify before your first commit:

```bash
git check-ignore -v .env php-site/config.php
git ls-files | grep -E '(^|/)\.env$|config\.php$'   # must print nothing
```

### 4. Terminate TLS and never expose the app port

`deploy/nginx/kinobot.conf` redirects `:80` to `:443` and proxies only to
`127.0.0.1:8000`. Keep uvicorn, PostgreSQL and Redis on loopback.

### 5. Harden SSH on the host

Key-based authentication only:

```bash
# /etc/ssh/sshd_config
PasswordAuthentication no
PermitRootLogin prohibit-password
```

### 6. Turn on the platform guards

`TELEGRAM_ONLY=true`, `WAF_ENABLED=true`, `UNIFORM_404=true`,
`RATE_LIMIT_ENABLED=true` are on by default. Do not disable them in production.

### 7. Rotate on a schedule

| Secret | Rotation effect |
| --- | --- |
| `SECRET_KEY` | every JWT becomes invalid — all users re-authenticate |
| `MEDIA_SIGNING_KEY` | existing media URLs expire (supports a `_OLD` grace key) |
| `LINK_SIGNING_KEY` | existing one-time web links expire (same `_OLD` grace) |
| `BOT_TOKEN` | @BotFather → `/revoke` |
| Admin password | re-run the seed / update the hash in the config |

---

## Security model in one page

```
Telegram client
      │  initData (HMAC-SHA256, signed by the bot token)
      ▼
WebApp (React)  ──►  FastAPI  ──►  PostgreSQL
      │                 │            Redis (sessions, rate limits)
      │                 └──►  signed HLS URLs (short-lived)
      ▼
   nginx  ──►  media on disk
```

* **Identity comes from Telegram, not the browser.** `initData` is verified
  server-side with the bot token; a request without a valid signature gets
  `401` before it reaches any business logic.
* **No token is stored in `localStorage`.** The access token lives in memory,
  the refresh token in an `httpOnly` `Secure` `SameSite=Strict` cookie and is
  rotated on every use. Replaying a rotated refresh token revokes the session.
* **Default deny.** Every `/api/*` path is closed unless explicitly listed in
  the public allow-list.
* **Media is not static.** HLS playlists and segments require a signed,
  short-lived stream token, and the subscription is re-checked at verification
  time — cancelling a subscription stops playback at once.
* **Admin area is a separate JWT audience** (`type=admin`) with
  `SUPER_ADMIN` / `ADMIN` / `MODERATOR` roles; every admin action is written to
  `audit_logs`.
* **Uploads are validated** by MIME type and size in `app/core/upload_guard.py`;
  filenames are generated server-side.

---

## Dependency hygiene

```bash
python -m pip install -r backend/requirements.txt
python -m pip list --outdated
npm audit --prefix frontend
```

Ranges in `requirements.txt` are intentionally non-pinned within a minor line so
that security patches can be picked up; run the test suite after every bump.
