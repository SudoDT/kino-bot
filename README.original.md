# 🎬 KinoBot — Telegram-only onlayn kino platformasi

FastAPI backend + Aiogram 3 bot + React Telegram WebApp + admin API.
Bitta baza, bitta backend: bot, WebApp va admin bir xil hisobdan foydalanadi.

---

## 1. Arxitektura

```
kino bot/
├── backend/            FastAPI + SQLAlchemy 2 (async) + Alembic
│   └── app/
│       ├── core/       config, security (initData/JWT), middleware (default-deny)
│       ├── db/         engine, session, Base
│       ├── models/     41 jadval (users, sessions, movies, payments, ...)
│       ├── schemas/    Pydantic sxemalar
│       ├── api/v1/     auth, catalog, playback, profile, billing, admin_*
│       └── services/   biznes-logika (auth, device, subscription, wallet, video)
├── bot/                Aiogram 3 bot (WebApp tugmalari + support)
├── frontend/           React + Vite + TS + Tailwind (Telegram WebApp)
├── deploy/             nginx, systemd, setup.sh, update.sh
├── scripts/            backup.sh, transcode.sh, gen_secrets.py
└── tests/              initData, middleware, IDOR, refresh-rotation testlari
```

**Muhim:** platforma **faqat Telegram ichida** ishlaydi. WebApp URL'i brauzerda
ochilsa `initData` bo'sh bo'ladi va API token bermaydi — himoya frontendda emas,
**backendda**.

---

## 2. Tez boshlash (lokal)

```bash
# 1) Kutubxonalar (Python 3.10.12+)
python -m pip install -r backend/requirements.txt

# 2) Konfiguratsiya
cp .env.example .env            # Windows: copy .env.example .env
python scripts/gen_secrets.py   # SECRET_KEY / FERNET_KEY ni .env ga qo'ying
#   BOT_TOKEN ni @BotFather dan oling

# 3) Baza + seed (tariflar, janrlar, sozlamalar, super admin, demo kontent)
cd backend && python -m app.seed --demo && cd ..

# 4) Backend
cd backend && python -m uvicorn app.main:app --reload --port 8000

# 5) Frontend (Node 20+)
cd frontend && npm install && npm run dev     # http://127.0.0.1:5173

# 6) Bot
cd bot && python main.py
```

Frontend'ni oddiy brauzerda ochsangiz **"Ilovani Telegram orqali oching"**
ekrani chiqadi — bu to'g'ri xatti-harakat.

---

## 3. Testlar

```bash
python -m pytest tests/ -v
```

| Fayl | Qamrov |
|---|---|
| `test_initdata.py` | to'g'ri imzo, buzilgan imzo, eski/kelajak `auth_date`, hash yo'q, noto'g'ri bot token, buzilgan JSON, 8KB limit |
| `test_security.py` | tokensiz/buzuq/eskirgan token, refresh-token access sifatida, IDOR, qurilma limiti, refresh rotatsiya + reuse, admin rol, security headerlar, validation shakli |

Natija: **40 test o'tadi**.

---

## 4. Xavfsizlik qatlami

### 4.1 initData tekshiruvi (`app/core/security.py`)

```
secret_key    = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)
data_check    = "\n".join(sorted("key=value"))   # hash/signature dan tashqari
expected_hash = HMAC_SHA256(key=secret_key, msg=data_check)
```

* `hmac.compare_digest` — constant-time taqqoslash.
* `auth_date` 1 soatdan eski bo'lsa rad (`TELEGRAM_INITDATA_MAX_AGE=3600`).
* Kelajakdagi `auth_date` (>5 daqiqa) rad.
* `user` JSON xavfsiz parse, `user.id` majburiy va musbat.
* Ixtiyoriy Ed25519 (`TELEGRAM_ED25519_PUBLIC_KEY` berilganda).
* 8 KB dan katta initData rad.

### 4.2 Tokenlar

| Token | Joyi | Muddat | Izoh |
|---|---|---|---|
| access JWT | frontend **xotirasida** | 15 daq | `sub, iat, exp, jti, sid` |
| refresh (opaque) | httpOnly + Secure + SameSite=Strict cookie | 30 kun | har ishlatishda rotatsiya |
| stream JWT | URL query | 15 daq | `mid`/`eid` + obuna tekshiruvi |

* Refresh token javob tanasida **hech qachon** qaytmaydi (`refresh_token: ""`).
* Rotatsiya qilingan token qayta kelsa — butun sessiya bekor qilinadi.

---

## 5. Default-deny middleware (`app/core/middleware.py`)

Har bir `/api/*` yo'li **yopiq**, agar oq ro'yxatda bo'lmasa. Tokensiz yoki
yaroqsiz tokenda umumiy `401 {"code":"unauthorized"}` qaytadi — ichki sabab
(eskirgan / buzuq / bekor qilingan) oshkor qilinmaydi.

**Ochiq qolgan endpointlar va sabablari:**

| Endpoint | Nega ochiq |
|---|---|
| `POST /auth/telegram` | Kirish nuqtasi; initData imzosi bilan himoyalangan |
| `POST /auth/refresh` | httpOnly cookie + rotatsiya + reuse-detection |
| `POST /auth/logout` | Cookie'ni tozalash |
| `GET /meta/public`, `/plans`, `/genres`, `/mandatory-channels` | maxfiy bo'lmagan konfiguratsiya |
| `GET /catalog/{home,movies,series,search}` | ommaviy katalog (shaxsiy ma'lumot yo'q) |
| `GET /stream/verify` | nginx `auth_request`; imzolangan token — credential |
| `POST /payments/{webhooks,payme,click/*}` | provayder callback'lari (imzo tekshiriladi) |
| `GET /health`, `/docs` (faqat dev) | monitoring / hujjat |

**Bearer majburiy:** `/profile*`, `/favorites*`, `/ratings`, `/comments` (yozish),
`/progress`, `/subscription*`, `/wallet*`, `/promo*`, `/auth/me`, `/auth/devices*`,
`/movies/{id}/stream`, `/episodes/{id}/stream`.

**Admin JWT + rol majburiy:** barcha `/admin/*`.

### 5.1 IDOR va ruxsatlar

* Foydalanuvchi ID'si **hech qachon** body/query'dan olinmaydi — faqat JWT `sub`dan.
* Begona sessiyani o'chirish → `403 forbidden`.
* Admin yo'llari alohida JWT audiensi (`type=admin`) va
  `SUPER_ADMIN / ADMIN / MODERATOR` rollari bilan.
* Ban qilingan foydalanuvchining barcha sessiyalari darhol bekor qilinadi.
* Kino/serial ochilishi (access level) har so'rovda qayta tekshiriladi, shu
  jumladan `/stream/verify` da — obuna tugasa oqim darhol to'xtaydi.

### 5.2 Boshqa choralar

* Rate limit: `/auth/telegram` 10/daq (IP), login 10/daq, API 240/daq.
* CORS: faqat `WEBAPP_URL` + `ALLOWED_ORIGINS`.
* Headerlar: CSP (`frame-ancestors` Telegram domenlari bilan), HSTS, `nosniff`,
  `Referrer-Policy`, `Permissions-Policy`.
* Xatolar: stack trace clientga chiqmaydi.
* Loglar: rad etilgan initData sababi + IP; tokenlar hech qachon logga yozilmaydi.
* To'lov sirlari DB'da Fernet bilan shifrlangan; API'da faqat mask ko'rinadi.
* Chek yuklash: MIME + hajm tekshiruvi, fayl nomi serverda generatsiya qilinadi.

---

## 6. `.env` o'zgaruvchilari (asosiylari)

```env
ENV=production
SECRET_KEY=<64+ belgi random>
DATABASE_URL=postgresql+asyncpg://kinobot:pass@127.0.0.1:5432/kinobot
BOT_TOKEN=123456:AA...
BOT_USERNAME=kinobot_bot
WEBAPP_URL=https://kinobot.example.com
ALLOWED_ORIGINS=["https://kinobot.example.com"]
TELEGRAM_ONLY=true
TELEGRAM_INITDATA_MAX_AGE=3600
STORAGE_DIR=/srv/kinobot/storage
FIRST_ADMIN_EMAIL=admin@example.com
FIRST_ADMIN_PASSWORD=<kuchli parol>
```

To'liq ro'yxat `.env.example` da.


---

## 7. VPS deploy (Ubuntu 22.04/24.04)

```bash
sudo bash deploy/setup.sh          # paketlar, venv, baza, systemd, nginx
# .env ni tahrirlang (SECRET_KEY, BOT_TOKEN, DATABASE_URL, ALLOWED_ORIGINS)
cd /srv/kinobot/backend && sudo -u kinobot /srv/kinobot/venv/bin/python -m app.seed
sudo systemctl start kinobot-api kinobot-bot
sudo certbot --nginx -d kinobot.example.com -d www.kinobot.example.com
```

* Yangilash: `sudo bash deploy/update.sh`
* Backup: `sudo bash scripts/backup.sh` (cron `0 3 * * *`)
* Telegram: @BotFather → `/setmenubutton` → `https://kinobot.example.com`
* Video: `bash scripts/transcode.sh film.mp4 movies 12` → HLS renditions

---

## 8. Qo'lda sinash (xavfsizlik checklist)

1. **Brauzerda ochish** — `https://kinobot.example.com`: "Ilovani Telegram orqali oching"
   ekrani chiqadi, API chaqirilmaydi.
2. **API'ni to'g'ridan-to'g'ri:**
   ```bash
   curl -i https://api.kinobot.example.com/api/v1/profile
   # 401 {"code":"unauthorized","message":"Avtorizatsiya talab qilinadi"}
   ```

---

## 11. Pentest natijalari (audit + tuzatishlar)

`python scripts/pentest.py http://127.0.0.1:8000` — 10 ta tekshiruv, **10/10 SECURE**.

### Topilgan va tuzatilgan zaifliklar

| # | Daraja | Zaiflik | Fayl (tuzatish) |
|---|---|---|---|
| 1 | **CRITICAL** | `/media` oddiy `StaticFiles` mount edi → token'siz HLS yuklab olish va **boshqa foydalanuvchilarning to'lov cheklari** (karta raqami, F.I.Sh.) ochiq edi | `app/api/media.py` — to'liq avtorizatsiyalangan media router: `hls/**` imzolangan stream token + obuna qayta tekshiruvi, `receipts/**` faqat egasi/admin, `temp/**` hech qachon |
| 2 | **HIGH** | Refresh-token reuse **o'lik kod**: rotatsiyadan keyin eski hash topilmasdi → o'g'irlangan sessiya tirik qolardi | `device_service.find_by_any_refresh_hash()`, `auth_service._revoke_for_reuse()`, `auth.py` — replay aniqlanadi va butun sessiya bekor qilinadi (`refresh_reuse`) |
| 3 | **HIGH** | `X-Forwarded-For` har qanday peer'dan qabul qilinardi → IP rate-limit, lockout, qurilma fingerprint chetlab o'tilar edi | `deps.client_ip()` + `TRUSTED_PROXIES` (default `127.0.0.1/32`, `::1/128`) — XFF faqat ishonchli proxy'dan |
| 4 | **HIGH** | `/stream/verify` path tekshiruvi `in` (substring) — `../` bilan boshqa kontentga o'tish mumkin edi | `playback.verify_stream_access()` — aniq segment taqqoslash `["hls","movies","<id>"]` |
| 5 | **MEDIUM** | `/progress` mavjud bo'lmagan ID bilan 500 + `views_count` cheksiz shishirilar edi | `playback.save_progress()` target validatsiyasi, `stream_service.save_progress()` unique-viewer hisoblagichi |
| 6 | **MEDIUM** | Pagination chegaralanmagan (`page=-5`, `page_size=100000`) | `billing.py` — `Query(ge=1, le=...)` |
| 7 | **MEDIUM** | Payme bekor qilingan (`cancelled`) tranzaksiyani qayta tasdiqlashi mumkin edi (ikki marta pul tushishi) | `payments/payme.py` — `CheckPerformTransaction`/`CreateTransaction`/`PerformTransaction`/`CheckTransaction` holat tekshiruvi |
| 8 | **LOW** | Clickjacking — faqat CSP `frame-ancestors` bilan (eski brauzerlarda yo'q) | `middleware._harden()` — izoh bilan hujjatlashtirildi; Telegram iframe'i uchun XFO ataylab qo'yilmadi |
| 9 | **LOW** | nginx `/media/` uchun umumiy `root` — backend himoyasi nginx'da takrorlanmas edi | `deploy/nginx/kinobot.conf` — `hls/` (auth_request), `receipts/` (auth_request + no-store), temp/blok, qolgani fail-closed `return 404` |

### Regression testlar

`tests/test_pentest_fixes.py` — 17 test (media, traversal, refresh replay, XFF, stream binding, progress, pagination).

```

---

## 12. Real deploy (Ubuntu container, systemd yo'q) — bajarilgan

Server: `fakelogin.example.com` (192.0.2.10), Ubuntu 24.04, PID1=sshd (systemd **yo'q**), 4 vCPU / 16 GB.

### Jarayon (skriptlar `scripts/` ichida)
```bash
# 1) fayllarni yuborish (SFTP bloklangan hostlarda ham ishlaydi)
python scripts/upload_chunked.py

# 2) paketlar + venv + baza + seed + supervisor + nginx
#    (deploy/deploy_container.sh 1-qism: apt + venv)
#    (scripts/fix_supervisor2.sh: socket, .env, restart)

# 3) holat
supervisorctl status
curl -s http://127.0.0.1:8000/health
```

### O'rnatilgan komponentlar
| Komponent | Sozlama |
|---|---|
| PostgreSQL 16 | `initdb` bilan qo'lda yaratildi (klaster yo'q edi), `127.0.0.1:5432`, `scram-sha-256` |
| Redis 7 | `bind 127.0.0.1 -::1`, `requirepass`, `protected-mode yes` |
| nginx | `127.0.0.1:80`, `server_tokens off`, `limit_req`/`limit_conn`, WAF `return 444`, secure_link |
| supervisor | `kinobot-api` (uvicorn 2 worker), `kinobot-bot` (aiogram polling) |
| fastapi | `127.0.0.1:8000` (faqat loopback) |

### Kalit almashtirish (rotation)

**`SECRET_KEY`** — barcha JWT bekor bo'ladi (foydalanuvchilar qayta kiradi):
```bash
NEW=$(python3 -c "import secrets;print(secrets.token_urlsafe(64))")
sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$NEW|" /srv/kinobot/.env
supervisorctl restart kinobot-api
```

**`MEDIA_SIGNING_KEY`** — uzluksiz o'tish (eski kalit 1 soat amal qiladi):
```bash
OLD=$(grep '^MEDIA_SIGNING_KEY=' /srv/kinobot/.env | cut -d= -f2-)
NEW=$(python3 -c "import secrets;print(secrets.token_urlsafe(48))")
sed -i "s|^MEDIA_SIGNING_KEY_OLD=.*|MEDIA_SIGNING_KEY_OLD=$OLD|" /srv/kinobot/.env
sed -i "s|^MEDIA_SIGNING_KEY=.*|MEDIA_SIGNING_KEY=$NEW|" /srv/kinobot/.env
supervisorctl restart kinobot-api
# 1 soatdan keyin MEDIA_SIGNING_KEY_OLD ni bo'shatish mumkin
```

**`LINK_SIGNING_KEY`** — xuddi shunday `LINK_SIGNING_KEY_OLD` bilan.

**`BOT_TOKEN`** — @BotFather `/revoke` → yangi token → `.env` → `supervisorctl restart kinobot-bot`.

### Zaxira va tiklash
```bash
# Zaxira (kunlik cron tavsiya etiladi)
bash /srv/kinobot/scripts/backup.sh

# Tiklash
sudo -u postgres pg_restore -d kinobot /srv/kinobot/backups/db_YYYYMMDD_HHMMSS.dump
tar xzf /srv/kinobot/backups/storage_YYYYMMDD_HHMMSS.tar.gz -C /srv/kinobot/storage
supervisorctl restart kinobot-api
```

### Tekshirilgan natijalar (2026-11-14)
```
pytest tests/                  → 158 passed
supervisorctl status           → kinobot-api RUNNING, kinobot-bot RUNNING
nginx orqali 9 endpoint        → 200/404/000 (kutilganidek)
seed: plans 3, genres 10, star products 3, settings 17, admins 1
telegram: @kinobot_example_bot id=123456789, polling faol, pending_updates=0
```

To'liq audit hisoboti: [`AUDIT_REPORT.md`](AUDIT_REPORT.md)

python -m pytest tests/            # 57 passed
python scripts/pentest.py http://127.0.0.1:8000   # 10/10 secure
```

### Yangi `.env` o'zgaruvchisi

```env
# X-Forwarded-For faqat shu manzillardan ishonchli (nginx localhost'da)
TRUSTED_PROXIES=["127.0.0.1/32","::1/128"]
```

3. **Soxta token:** `-H "Authorization: Bearer abc"` → 401.
4. **Buzilgan initData:**
   ```bash
   curl -i -X POST https://api.kinobot.example.com/api/v1/auth/telegram \
        -H "Content-Type: application/json" \
        -d '{"initData":"auth_date=1&user=%7B%22id%22%3A1%7D&hash=deadbeef"}'
   # 401 invalid_init_data
   ```
5. **Eski initData** (2 soat oldingi `auth_date`, to'g'ri imzo) → 401.
6. **Admin yo'li foydalanuvchi tokeni bilan** → 403.
7. **IDOR:** A tokeni bilan B sessiyasini o'chirish → 403.
8. **Qurilma limiti:** FREE tarifda 3-qurilma → `409 device_limit_reached`.
9. **Refresh reuse:** eski cookie bilan `/auth/refresh` → 401, sessiya yopiladi.
10. **Headerlar:** `curl -I https://kinobot.example.com` → CSP, HSTS, nosniff mavjud.

---

## 9. Qolgan xavflar / keyingi qadamlar

* **IP manbasi** — `X-Forwarded-For` faqat nginx ishonchli bo'lsa to'g'ri;
  `--forwarded-allow-ips` ni `127.0.0.1` da qoldiring.
* **Video DRM yo'q** — HLS segmentlar token bilan himoyalangan; to'liq DRM
  (Widevine/FairPlay) yoki segment-level token keyingi bosqich.
* **Email/parol oqimi** — `TELEGRAM_ONLY=true` bo'lganda o'chirilgan; yoqish uchun
  `auth/register` va `auth/login` ni middleware oq ro'yxatiga qo'shing + SMTP.
* **Admin 2FA (TOTP)** — tavsiya etiladi.
* **Redis** — ko'p worker'da rate limit/sessiya uchun `REDIS_URL` ni yoqing.
* **Logrotatsiya / monitoring** — `logrotate`, uptime-check, Sentry (serverda).
* **Node.js** — frontend build uchun serverda Node 20+ kerak (setup.sh tekshiradi).

---

## 10. Admin API

```
POST  /api/v1/admin/auth/login                 # email+parol -> admin JWT (8 soat)
GET   /api/v1/admin/stats                      # real statistika
GET   /api/v1/admin/users?q=                   # qidiruv
POST  /api/v1/admin/users/{id}/balance         # balans qo'shish
POST  /api/v1/admin/users/{id}/balance/deduct
POST  /api/v1/admin/users/{id}/subscription
POST  /api/v1/admin/users/{id}/ban
GET   /api/v1/admin/users/{id}/sessions
DELETE/api/v1/admin/users/{id}/sessions/{sid}
POST  /api/v1/admin/payments/manual/{id}/approve|reject
GET   /api/v1/admin/payments/providers
PATCH /api/v1/admin/payments/providers/{code}
POST  /api/v1/admin/payments/providers/{code}/test
GET   /api/v1/admin/payments/webhooks
GET   /api/v1/admin/movies   POST/PATCH/DELETE
GET   /api/v1/admin/settings  PATCH
PATCH /api/v1/admin/plans/{code}
GET   /api/v1/admin/support   POST /answer
GET   /api/v1/admin/audit-logs
```

Barcha admin amallari `audit_logs` jadvaliga yoziladi.

* `localStorage` / `sessionStorage` ishlatilmaydi.
