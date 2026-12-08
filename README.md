<div align="center">

# 🎬 KinoBot

**Telegram-only onlayn kino platformasi**

FastAPI backend · Aiogram 3 bot · React Telegram WebApp · Admin API · PHP qo'shimcha sayt

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Aiogram](https://img.shields.io/badge/Aiogram-3.x-2CA5E0?logo=telegram&logoColor=white)](https://docs.aiogram.dev/)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![PHP](https://img.shields.io/badge/PHP-8.3%2B-777BB4?logo=php&logoColor=white)](https://www.php.net/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

</div>

---

## Mundarija

- [Bu nima?](#bu-nima)
- [Nega Telegram-only?](#nega-telegram-only)
- [Arxitektura](#arxitektura)
- [Xususiyatlar](#xususiyatlar)
- [Texnologiyalar](#texnologiyalar)
- [Tez boshlash](#tez-boshlash)
- [Testlar](#testlar)
- [Xavfsizlik modeli](#xavfsizlik-modeli)
- [Deploy](#deploy)
- [Konfiguratsiya](#konfiguratsiya)
- [Loyiha tuzilmasi](#loyiha-tuzilmasi)
- [Hissa qo'shish](#hissa-qoshish)
- [Litsenziya](#litsenziya)

---

## Bu nima?

KinoBot — Telegram ichida ishlaydigan to'liq onlayn kino va serial platformasi.
Foydalanuvchi botdan WebApp'ni ochadi, katalogdan film tanlaydi, obuna yoki
hamyon orqali to'lov qiladi va HLS oqimida tomosha qiladi.

Uchta mustaqil interfeys **bitta baza va bitta backend** ustida ishlaydi:

| Interfeys | Kim uchun | Texnologiya |
| --- | --- | --- |
| **Bot** | foydalanuvchi | Aiogram 3, long polling |
| **WebApp** | foydalanuvchi | React 18 + Vite + Tailwind, Telegram WebApp SDK |
| **Admin API** | administrator | REST + alohida JWT audience |
| **PHP sayt** | qo'shimcha veb-kirish nuqtasi | PHP 8.3+, o'z auth stack'i |

---

## Nega Telegram-only?

Bu qasddan qilingan arxitektura qarori, kamchilik emas.

```
Brauzerda ochilsa  →  initData bo'sh  →  imzo yo'q  →  API token bermaydi
```

Foydalanuvchi identifikatsiyasi **Telegram tomonidan imzolanadi**:

```
secret_key    = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)
data_check    = "\n".join(sorted("key=value"))        # hash/signature'siz
expected_hash = HMAC_SHA256(key=secret_key, msg=data_check)
```

`BOT_TOKEN` faqat serverda bo'lgani uchun imzoni faqat server tekshira oladi.
Frontend'dagi har qanday "himoya"ni chetlab o'tish befoyda — **tekshiruv
backendda**. Shu sababli ro'yxatdan o'tish, parol tiklash va email tasdiqlash
oqimlari umuman yo'q: hisob Telegram hisobidir.

---

## Arxitektura

```mermaid
flowchart TB
    U[Telegram foydalanuvchi] -->|WebApp initData| FE[React WebApp]
    U -->|/start, /video| BOT[Aiogram 3 bot]
    BOT -->|HTTPS| API
    FE -->|HTTPS Bearer + cookie| API

    API[FastAPI backend] --> PG[(PostgreSQL)]
    API --> RD[(Redis<br/>sessiya, rate limit)]
    API --> FS[(storage<br/>HLS, poster, chek)]

    NG[nginx] -->|auth_request| API
    NG -->|imzolangan token| FS

    ADM[Admin panel] -->|admin JWT| API
```

```text
kino bot/
├── backend/          FastAPI + SQLAlchemy 2 (async) + Alembic
│   └── app/
│       ├── core/     config, security (initData/JWT), middleware, seclayer,
│       │             upload_guard, media_signing, login_guard, keyring
│       ├── db/       engine, session, Base
│       ├── models/   users, sessions, catalog, payments, stars, verification
│       ├── schemas/  Pydantic sxemalar
│       ├── api/v1/   auth, catalog, playback, profile, billing, stars,
│       │             admin_auth, admin_users, admin_content,
│       │             admin_payments, admin_studio, admin_verification
│       └── services/ biznes-logika + payments/{payme,click,manual}
├── bot/              Aiogram 3 (WebApp tugmalari, to'lov, support)
├── frontend/         React + Vite + TypeScript + Tailwind
├── php-site/         PHP 8.3 kirish nuqtasi (o'z sessiya/CSRF/TOTP stack'i)
├── deploy/           nginx, systemd, setup.sh, update.sh
├── scripts/          gen_secrets, transcode, backup, pentest, live_check
└── tests/            initData, security, IDOR, seclayer, stars, guard
```


---

## Xususiyatlar

### Katalog va tomosha
- Filmlar, seriallar, mavsum va qismlar (seasons / episodes)
- Janrlar, qidiruv, saralash, tavsiyalar, sevimlilar
- HLS transcode: `240p / 360p / 720p / 1080p`, 6 soniyalik segmentlar
- Imzolangan oqim URL'lari — token muddati 15 daqiqa
- Tomosha jarayonini saqlash, "ko'rilgan" hisoblagichi

### To'lov va obuna
- **Telegram Stars (XTR)** — buyurtma, refund, admin boshqaruvi
- **Payme** — to'liq protokol (`CheckPerformTransaction`, `CreateTransaction`,
  `PerformTransaction`, `CheckTransaction`, `CancelTransaction`)
- **Click** — `Prepare` / `Complete`
- **Manual** — chek yuklash, admin tasdiqlashi
- Tariflar (plans), hamyon (wallet), promo kodlar
- To'lov sirlari bazada **Fernet** bilan shifrlangan, API'da faqat mask

### Admin
- Foydalanuvchilar: qidiruv, balans, obuna, ban, sessiyalar
- Kontent: film/serial CRUD, media yuklash, transcode navbati
- To'lovlar: provayderlar, webhook tarixi, qo'lda tasdiqlash
- Verifikatsiya (geo + kamera), yagona log ko'ruvchisi
- Har bir amal `audit_logs` ga yoziladi

### Bot
- WebApp tugmalari, katalog xabarlari, video jo'natish
- Stars orqali to'lov oqimi
- Support murojaatlari
- Matn xavfsizligi (`textsafe.py`) — HTML escape

---

## Texnologiyalar

| Qatlam | Tanlov | Versiya |
| --- | --- | --- |
| Backend | FastAPI | `>=0.115.6,<0.116` |
| ASGI | uvicorn[standard] | `>=0.30,<0.35` |
| ORM | SQLAlchemy (async) | `>=2.0.36,<2.1` |
| Migratsiya | Alembic | `>=1.14,<1.15` |
| DB drayver | asyncpg / aiosqlite | `>=0.30,<0.31` / `>=0.20,<0.21` |
| Validatsiya | Pydantic v2 | `>=2.9,<2.13` |
| JWT | PyJWT | `>=2.10,<3` |
| Parol xeshi | bcrypt | `>=4.2,<6` |
| Kripto | cryptography (Fernet) | `>=43` |
| HTTP klient | httpx | `>=0.27,<0.29` |
| Kesh/sessiya | redis | `>=5.0,<6` |
| Bot | aiogram | `>=3.15,<3.24` |
| Test | pytest + pytest-asyncio | `>=8.3,<9` / `>=0.24,<1.0` |
| Frontend | React / Vite / TS / Tailwind | 18.3 / 5.4 / 5.7 / 3.4 |
| Video | hls.js | `^1.5.17` |
| PHP sayt | PHP + MySQL | 8.3+ |

---

## Tez boshlash

### Talablar

- Python **3.10.12+**
- Node.js **20+** (faqat frontend build uchun)
- PostgreSQL **14+** yoki SQLite (lokal sinov)
- Redis (ixtiyoriy, lokalda xotira ichida ishlaydi)
- ffmpeg / ffprobe (video transcode uchun)

### 1. Kutubxonalar

```bash
python -m pip install -r backend/requirements.txt

---

## Testlar

```bash
python -m pytest tests/ -v
```

Testlar bazasi — SQLite (in-memory), tashqi tarmoq talab qilinmaydi.

| Fayl | Testlar | Qamrov |
| --- | ---: | --- |
| `test_seclayer.py` | 47 | risk, sessiya, replay, step-up, rate limit, audit |
| `test_security.py` | 27 | tokensiz so'rov, IDOR, refresh reuse, admin rol, headerlar |
| `test_stars.py` | 20 | XTR buyurtma, refund, limitlar |
| `test_pentest_fixes.py` | 17 | media traversal, XFF, stream binding, pagination |
| `test_audit_fixes.py` | 15 | audit topilmalari regressiyasi |
| `test_initdata.py` | 12 | imzo, `auth_date`, buzilgan JSON, 8 KB limit |
| `test_config_parsing.py` | 10 | `.env` parse, JSON ro'yxatlar, default'lar |
| `test_guard.py` | 9 | IP bloklash, TTL, rate limit oynasi |
| `test_bot_config.py` | 7 | bot konfiguratsiyasi |

Pentest skripti (lokal API'ga qarshi):

```bash
python scripts/pentest.py http://127.0.0.1:8000
```

---

## Xavfsizlik modeli

Batafsil: [`SECURITY.md`](SECURITY.md)

### Default-deny middleware

Har bir `/api/*` yo'li **yopiq**, oq ro'yxatda bo'lmasa. Tokensiz so'rov
umumiy `401 {"code":"unauthorized"}` oladi — aniq sabab (eskirgan / buzuq /
bekor qilingan) oshkor qilinmaydi.

**Ochiq endpointlar va sabablari:**

| Endpoint | Nega ochiq |
| --- | --- |
| `POST /auth/telegram` | kirish nuqtasi — initData imzosi bilan himoyalangan |
| `POST /auth/refresh` | httpOnly cookie + rotatsiya + reuse-detection |
| `POST /auth/logout` | cookie'ni tozalash |
| `GET /meta/public`, `/plans`, `/genres` | maxfiy bo'lmagan konfiguratsiya |
| `GET /catalog/*` | ommaviy katalog, shaxsiy ma'lumot yo'q |
| `GET /stream/verify` | nginx `auth_request`; imzolangan token — credential |
| `POST /payments/*` | provayder callback'lari, imzo tekshiriladi |
| `GET /health` | monitoring |

### Tokenlar

| Token | Joyi | Muddat | Izoh |
| --- | --- | --- | --- |
| access JWT | frontend **xotirasida** | 15 daq | `sub, iat, exp, jti, sid` |
| refresh (opaque) | httpOnly + Secure + SameSite=Strict cookie | 30 kun | har ishlatishda rotatsiya |

---

## Deploy

### Variant A — systemd (klassik VPS)

```bash
sudo bash deploy/setup.sh                 # paketlar, venv, baza, systemd, nginx
# .env ni tahrirlang
cd /srv/kinobot/backend && sudo -u kinobot /srv/kinobot/venv/bin/python -m app.seed
sudo systemctl start kinobot-api kinobot-bot
sudo certbot --nginx -d kinobot.example.com -d www.kinobot.example.com
```

Keyingi yangilanishlar:

```bash
sudo bash deploy/update.sh
sudo bash scripts/backup.sh       # cron: 0 3 * * *
```

### Variant B — konteyner (systemd yo'q)

Ba'zi VPS'larda PID 1 — `sshd`, systemd mavjud emas. Bunda:

```bash
bash deploy/deploy_container.sh   # apt + venv + baza + seed + supervisor + nginx
supervisorctl status
curl -s http://127.0.0.1:8000/health
```

### Video tayyorlash

```bash
bash scripts/transcode.sh film.mp4 movies 12
# → storage/hls/movies/12/{240p,360p,720p,1080p}/index.m3u8
```

### Telegram WebApp ulash

@BotFather → `/setmenubutton` → `https://your-domain.example`

---

## Konfiguratsiya

To'liq ro'yxat — [`.env.example`](.env.example). Eng muhimlari:

```env
# --- umumiy ---
APP_NAME=KinoBot
ENV=production
DEBUG=false
TIMEZONE=Asia/Tashkent

# --- ma'lumotlar bazasi ---
DATABASE_URL=postgresql+asyncpg://kinobot:CHANGE_ME@127.0.0.1:5432/kinobot

# --- sirlar (gen_secrets.py bilan generatsiya qiling) ---
SECRET_KEY=CHANGE_ME_GENERATE_A_LONG_RANDOM_SECRET_MIN_32_CHARS
FERNET_KEY=
LINK_SIGNING_KEY=
MEDIA_SIGNING_KEY=

# --- Telegram ---
BOT_TOKEN=123456789:REPLACE_WITH_REAL_TOKEN
BOT_USERNAME=your_bot
WEBAPP_URL=https://your-domain.example

# --- kirish nazorati ---
TELEGRAM_ONLY=true
ALLOWED_ORIGINS=https://your-domain.example
TRUSTED_HOSTS=your-domain.example,127.0.0.1

---

## Loyiha tuzilmasi

```text
.
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── deps.py            client_ip, auth deps
│   │   │   ├── media.py           avtorizatsiyalangan media router
│   │   │   └── v1/
│   │   │       ├── auth.py                 /auth/telegram, refresh, logout, me
│   │   │       ├── catalog.py              /catalog/{home,movies,series,search}
│   │   │       ├── playback.py             /progress, /stream/verify
│   │   │       ├── profile.py              /profile, /favorites, /devices
│   │   │       ├── billing.py              /plans, /subscription, /wallet, /promo
│   │   │       ├── stars.py                Telegram Stars (XTR)
│   │   │       ├── telegram_webhook.py
│   │   │       ├── admin_auth.py           admin JWT (8 soat)
│   │   │       ├── admin_users.py          balans, obuna, ban, sessiya
│   │   │       ├── admin_content.py        film/serial CRUD
│   │   │       ├── admin_payments.py       provayderlar, webhook, tasdiqlash
│   │   │       ├── admin_studio.py         media upload, transcode, reklama
│   │   │       └── admin_verification.py
│   │   ├── core/
│   │   │   ├── config.py          Pydantic Settings
│   │   │   ├── security.py        initData HMAC, JWT, bcrypt
│   │   │   ├── middleware.py      default-deny, seclayer, WAF, 404
│   │   │   ├── seclayer/          risk, sessions, replay, stepup,
│   │   │   │                      ratelimit, audit, gate, store, verify
│   │   │   ├── upload_guard.py    MIME/hajm tekshiruvi
│   │   │   ├── media_signing.py   imzolangan media URL
│   │   │   ├── login_guard.py     brute-force lockout
│   │   │   └── keyring.py         kalit rotatsiyasi
│   │   ├── models/    user, catalog, billing, payments, stars,
│   │   │              engagement, verification, misc
│   │   ├── services/  auth, device, subscription, wallet, stream, video,
│   │   │              verification, notification, settings, account,
│   │   │              payments/{base,payme,click,manual,registry}
│   │   └── seed.py    tariflar, janrlar, sozlamalar, super admin
│   ├── alembic/       migratsiyalar
│   └── requirements.txt
├── bot/
│   ├── main.py        Dispatcher, long polling
│   ├── config.py      bot settings
│   ├── api.py         backend bilan HTTP klient
│   ├── handlers/      start, menu, video, payments, support
│   ├── keyboards.py   inline/reply tugmalar
│   ├── middlewares.py
│   └── textsafe.py    HTML escape
├── frontend/
│   ├── src/pages/      Home, Catalog, Movie, Series, Search, Favorites,
│   │                   Profile, Subscription, Wallet
│   ├── src/components/ MovieCard, VideoPlayer, TelegramGate,
│   │                   BottomNav, Feedback
│   ├── src/lib/        api, telegram, tokenStore, types
│   ├── src/state/      AuthContext
│   └── package.json
├── php-site/
│   ├── app/Core/         Auth, AdminAuth, SessionGuard, Csrf, Totp,
│   │                     TokenService, RateLimit, Rbac, Crypto, Logger, Db,
│   │                     Router, View, Store, Compat, AuditLog
│   ├── app/Controllers/  Auth, Admin, Catalog, Movie, Home, Security
│   ├── app/Models/       Catalog, Favorite
│   ├── app/Views/        layout, home, catalog, movie, series, search, admin
│   ├── public/           index.php, api.php, .htaccess, assets/
│   └── config.example.php
├── deploy/
│   ├── nginx/         kinobot.conf, kinobot-container.conf
│   ├── systemd/       kinobot-api.service, kinobot-bot.service
│   ├── setup.sh
│   ├── update.sh
│   └── deploy_container.sh
├── scripts/
│   ├── gen_secrets.py      sirlarni generatsiya qilish
│   ├── transcode.sh        HLS renditions
│   ├── backup.sh           baza + storage
│   ├── pentest.py          lokal API auditi
│   ├── live_check.py       sog'liq tekshiruvi
│   ├── check_bot_token.py
│   ├── start_bot.sh
│   └── security_check.sh
├── tests/              initData, security, seclayer, stars, guard, config
├── .env.example
├── SECURITY.md
├── LICENSE
└── README.md
```

---

## Hissa qo'shish

1. Fork qiling va branch oching: `git checkout -b feature/nomi`
2. Kodni o'zgartiring, testlarni ishga tushiring: `python -m pytest tests/ -v`
3. Commit: `git commit -m "feat: qisqa tavsif"`
4. Push va Pull Request oching

**Commit qilishdan oldin:**

```bash
git diff --cached | grep -iE "password|secret|token|api[_-]?key" && echo "TO'XTA!"
git check-ignore -v .env php-site/config.php
```

Yangi maxfiy qiymat hech qachon commit qilinmasligi kerak. `.env.example` da
faqat `CHANGE_ME` / `FAKE_*` / `*.example.com` qiymatlari bo'ladi.

---

## Litsenziya

[MIT](LICENSE) © 2026 **SudoDT**

Kodni erkin ishlatishingiz, o'zgartirishingiz va tarqatishingiz mumkin —
litsenziya matni va mualliflik izohi saqlanib qolsa.

---

<div align="center">
<sub>KinoBot — Telegram-only kino platformasi · <a href="SECURITY.md">SECURITY.md</a></sub>
</div>

TRUSTED_PROXIES=127.0.0.1/32,::1/128

# --- himoya qatlamlari ---
WAF_ENABLED=true
UNIFORM_404=true
RATE_LIMIT_ENABLED=true

# --- bootstrap admin (faqat birinchi seed uchun) ---
FIRST_ADMIN_EMAIL=admin@your-domain.example
FIRST_ADMIN_PASSWORD=
```

### Kalitlarni almashtirish (rotation)

| Kalit | Natija | Uzluksiz o'tish |
| --- | --- | --- |
| `SECRET_KEY` | barcha JWT bekor — hamma qayta kiradi | yo'q |
| `MEDIA_SIGNING_KEY` | media URL'lari tugaydi | `MEDIA_SIGNING_KEY_OLD` (1 soat) |
| `LINK_SIGNING_KEY` | bir martalik havolalar tugaydi | `LINK_SIGNING_KEY_OLD` |
| `BOT_TOKEN` | @BotFather `/revoke` | yo'q |

```bash
NEW=$(python3 -c "import secrets;print(secrets.token_urlsafe(64))")
sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$NEW|" .env
supervisorctl restart kinobot-api    # yoki: systemctl restart kinobot-api
```

| stream JWT | URL query | 15 daq | `mid`/`eid` + obuna qayta tekshiruvi |

- Refresh token javob tanasida **hech qachon** qaytmaydi.
- Rotatsiya qilingan token qayta kelsa — **butun sessiya** bekor qilinadi.
- `localStorage` / `sessionStorage` ishlatilmaydi.

### Boshqa choralar

- **IDOR yo'q:** foydalanuvchi ID'si faqat JWT `sub`dan olinadi, body'dan emas.
- **Ban:** foydalanuvchining barcha sessiyalari darhol bekor qilinadi.
- **Rate limit:** auth 10/daq, qidiruv 30/daq, media 120/daq, API 240/daq.
- **WAF:** hajm chegarasi, bosqichli bloklash (60s → 600s → 3600s).
- **Uniform 404:** mavjud bo'lmagan yo'llar bir xil javob beradi.
- **Headerlar:** CSP (`frame-ancestors` Telegram domenlari bilan), HSTS,
  `nosniff`, `Referrer-Policy`, `Permissions-Policy`.
- **Upload:** MIME + hajm tekshiruvi (`upload_guard.py`), fayl nomi serverda
  generatsiya qilinadi.
- **Loglar:** rad etilgan initData sababi + IP yoziladi; **tokenlar hech qachon**
  logga tushmaydi.

```

### 2. Konfiguratsiya

```bash
cp .env.example .env          # Windows: copy .env.example .env
python scripts/gen_secrets.py # SECRET_KEY, FERNET_KEY,
                              # LINK_SIGNING_KEY, MEDIA_SIGNING_KEY
```

Keyin `.env` ni oching va to'ldiring:

```env
BOT_TOKEN=<@BotFather dan yangi token>
BOT_USERNAME=<bot username>
WEBAPP_URL=http://localhost:5173
FIRST_ADMIN_EMAIL=admin@example.com
FIRST_ADMIN_PASSWORD=<kuchli parol>
```

> ⚠️ Repozitoriydagi barcha qiymatlar — **placeholder**. `CHANGE_ME`,
> `FAKE_*_REPLACE_ME`, `fakelogin`, `fakeparol`. Ularni o'zgartirmasangiz
> ilova ishga tushmaydi.

### 3. Baza va seed

```bash
cd backend
python -m app.seed --demo     # tariflar, janrlar, sozlamalar,
                              # super admin, demo kontent
```

### 4. Backend

```bash
cd backend
python -m uvicorn app.main:app --reload --port 8000
```

- Swagger: <http://127.0.0.1:8000/docs>
- Health: <http://127.0.0.1:8000/health>

### 5. Frontend

```bash
cd frontend
npm install
npm run dev        # http://127.0.0.1:5173
```

Oddiy brauzerda **"Ilovani Telegram orqali oching"** ekrani chiqadi — bu
kutilgan xatti-harakat, xato emas (yuqoridagi [izohga](#nega-telegram-only) qarang).

### 6. Bot

```bash
cd bot
python main.py
```
