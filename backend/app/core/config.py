"""Application configuration loaded from environment variables."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent  # project root


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(BASE_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- general -------------------------------------------------------
    APP_NAME: str = "KinoBot"
    ENV: str = "development"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"
    BACKEND_URL: str = "http://localhost:8000"
    WEBSITE_URL: str = "http://localhost:5173"
    # Public origin the browser actually uses (may differ from BACKEND_URL when
    # a reverse proxy terminates TLS in front of us).
    PUBLIC_URL: str = ""
    TIMEZONE: str = "Asia/Tashkent"
    DEFAULT_LANGUAGE: str = "uz"
    SUPPORTED_LANGUAGES: Annotated[List[str], NoDecode] = ["uz", "ru"]

    # --- database ------------------------------------------------------
    # Production: postgresql+asyncpg://kinobot:password@localhost:5432/kinobot
    DATABASE_URL: str = "sqlite+aiosqlite:///./kinobot.db"
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 10

    # --- security ------------------------------------------------------
    SECRET_KEY: str = "change-me-in-production-please-set-a-long-random-secret"
    # --- rotating signing keys (see app/core/keyring.py) -----------------
    # Rotation is zero-downtime: promote NEXT into SECRET_KEY, keep the old
    # value in SECRET_KEY_OLD until the longest token TTL has elapsed.
    SECRET_KEY_NEXT: str = ""
    SECRET_KEY_OLD: str = ""
    # Optional longer chain, comma separated (oldest last).
    SECRET_KEY_RING: str = ""
    # Master key for encrypting stored provider credentials. Separate from the
    # signing keys so rotating a JWT key never bricks stored payments secrets.
    MASTER_ENCRYPTION_KEY: str = ""
    MASTER_ENCRYPTION_KEY_OLD: str = ""
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    # Grace window during which the immediately-previous refresh token is
    # accepted as a normal concurrent rotation instead of token theft.
    # A Telegram WebApp cold start rotates the token while another tab may
    # still hold the old cookie — rejecting that logged healthy users out.
    REFRESH_GRACE_SECONDS: int = 120
    STREAM_TOKEN_EXPIRE_MINUTES: int = 15
    SESSION_IDLE_TIMEOUT_DAYS: int = 45
    PASSWORD_MIN_LENGTH: int = 8
    BCRYPT_ROUNDS: int = 12
    FERNET_KEY: Optional[str] = None  # derived from SECRET_KEY when not set
    # Force the refresh cookie's `Secure` flag. None = infer from the public URL.
    COOKIE_SECURE: Optional[bool] = None
    # SameSite policy: "" (auto), "lax", "strict" or "none".
    # Auto = "none" over HTTPS (required inside the Telegram WebApp iframe),
    # "lax" for plain-HTTP local development.
    COOKIE_SAMESITE: str = ""

    # --- telegram ------------------------------------------------------
    BOT_TOKEN: str = ""
    BOT_USERNAME: str = ""
    # Shared secret the bot sends as X-Bot-Secret on machine-to-machine calls
    # (e.g. reporting a payment receipt). Empty = endpoint disabled.
    BOT_API_SECRET: str = ""

    # --- telegram stars (XTR) -------------------------------------------
    STARS_ENABLED: bool = True
    STARS_ORDER_TTL_SECONDS: int = 900  # pending orders expire after 15 min
    STARS_MAX_PENDING_ORDERS: int = 3   # per user
    STARS_SUBSCRIPTION_PERIOD: int = 2592000  # 30 days (Telegram requirement)
    STARS_ADMIN_REFUND_ENABLED: bool = True
    # Optional: also talk to api.telegram.org for refunds/reconciliation.
    TELEGRAM_API_BASE: str = "https://api.telegram.org"
    # Telegram webhook (only when you switch from long polling to a webhook).
    TELEGRAM_WEBHOOK_SECRET: str = ""
    # Shared secret the bot sends as X-Bot-Secret on machine-to-machine calls
    # (e.g. reporting a payment receipt). Empty = endpoint disabled.
    BOT_API_SECRET: str = ""
    WEBAPP_URL: str = "http://localhost:5173"
    TELEGRAM_INITDATA_MAX_AGE: int = 3600  # 1 hour replay protection
    TELEGRAM_INITDATA_FUTURE_SKEW: int = 300  # allow +5 min clock drift
    TELEGRAM_SUPPORT_ED25519: bool = True  # also accept the third-party signature
    TELEGRAM_ED25519_PUBLIC_KEY: str = ""  # hex public key (optional, from Bot API)
    TELEGRAM_ALLOWED_ORIGINS: Annotated[List[str], NoDecode] = []  # telegram domains are always allowed
    ADMIN_TELEGRAM_IDS: Annotated[List[int], NoDecode] = []

    # --- access control -------------------------------------------------
    TELEGRAM_ONLY: bool = True  # API accepts only Telegram-issued sessions
    ALLOWED_ORIGINS: Annotated[List[str], NoDecode] = []  # extra CORS origins (web app domain)
    TRUSTED_HOSTS: Annotated[List[str], NoDecode] = ["*"]
    BOOTSTRAP_PUBLIC_DOCS: bool = False  # /docs exposure in production
    # IPs/CIDRs whose X-Forwarded-For header is believed (nginx on localhost).
    TRUSTED_PROXIES: Annotated[List[str], NoDecode] = ["127.0.0.1/32", "::1/128"]

    # --- layer 1b: one-time signed web links ----------------------------
    # Independent from BOT_TOKEN so it can be rotated alone. 32+ bytes recommended.
    LINK_SIGNING_KEY: str = ""
    LINK_SIGNING_KEY_OLD: str = ""  # accepted during rotation only
    WEBAPP_LINK_TTL_SECONDS: int = 300

    # --- layer 3: signed media URLs -------------------------------------
    MEDIA_SIGNING_KEY: str = ""
    MEDIA_SIGNING_KEY_OLD: str = ""
    MEDIA_URL_TTL_SECONDS: int = 600  # 10 min; must exceed a viewing session

    # --- layer 4/5: uniform 404, WAF and rate limiting ------------------
    UNIFORM_404: bool = True  # never answer 401/403 to unauthenticated callers
    UNIFORM_404_DELAY_MS: int = 25  # constant delay to hide timing differences
    WAF_ENABLED: bool = True
    WAF_MAX_BODY_BYTES: int = 26_214_400  # 25 MB
    WAF_BLOCK_SECONDS: Annotated[List[int], NoDecode] = [60, 600, 3600]  # exponential ladder
    WAF_WHITELIST_IPS: Annotated[List[str], NoDecode] = []
    RATE_LIMIT_USER_PER_MINUTE: int = 120
    RATE_LIMIT_AUTH_PER_MINUTE: int = 10
    RATE_LIMIT_SEARCH_PER_MINUTE: int = 30
    RATE_LIMIT_MEDIA_PER_MINUTE: int = 120

    # --- storage / video -----------------------------------------------
    STORAGE_DIR: Path = BASE_DIR / "storage"
    MAX_UPLOAD_MB: int = 4096
    FFMPEG_BIN: str = "ffmpeg"
    FFPROBE_BIN: str = "ffprobe"
    HLS_SEGMENT_SECONDS: int = 6
    TRANSCODE_QUALITIES: Annotated[List[str], NoDecode] = ["240p", "360p", "720p", "1080p"]

    # --- redis (optional) ----------------------------------------------
    REDIS_URL: Optional[str] = None

    # --- rate limiting -------------------------------------------------
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_LOGIN_PER_MINUTE: int = 10
    RATE_LIMIT_API_PER_MINUTE: int = 240

    # --- bootstrap admin -----------------------------------------------
    # No default password: `python -m app.seed` refuses to run without it, so a
    # leaked repository can never bootstrap a known-credential super admin.
    FIRST_ADMIN_EMAIL: str = "admin@example.com"
    FIRST_ADMIN_PASSWORD: Optional[str] = None

    # --- media / cdn ----------------------------------------------------
    MEDIA_URL_PREFIX: str = "/media"
    BACKUP_DIR: Path = BASE_DIR / "backups"

    @field_validator("STORAGE_DIR", "BACKUP_DIR", mode="before")
    @classmethod
    def _expand_path(cls, value):
        path = Path(value).expanduser()
        return path if path.is_absolute() else (BASE_DIR / path).resolve()

    @field_validator("DATABASE_URL", mode="after")
    @classmethod
    def _normalise_database_url(cls, value: str) -> str:
        """Make a libpq-style URL safe for asyncpg.

        `asyncpg` rejects `sslmode=...`/`channel_binding=...` query params (they are
        libpq/psycopg options); it expects `ssl=...`. Leaving them in place makes the
        app fail at startup with "connect() got an unexpected keyword argument".
        """
        if not isinstance(value, str) or "+asyncpg" not in value:
            return value

        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

        parts = urlsplit(value)
        params = parse_qsl(parts.query, keep_blank_values=True)

        sslmode_to_asyncpg = {
            "disable": "disable",
            "allow": "prefer",
            "prefer": "prefer",
            "require": "require",
            "verify-ca": "verify-ca",
            "verify-full": "verify-full",
        }
        kept = []
        for key, val in params:
            if key in ("channel_binding", "sslcert", "sslkey", "sslrootcert"):
                continue  # asyncpg does not accept these as DSN kwargs
            if key == "sslmode":
                kept.append(("ssl", sslmode_to_asyncpg.get(val.lower(), "prefer")))
                continue
            kept.append((key, val))

        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment)
        )

    @field_validator(
        "SUPPORTED_LANGUAGES",
        "ALLOWED_ORIGINS",
        "TRUSTED_HOSTS",
        "TRUSTED_PROXIES",
        "TELEGRAM_ALLOWED_ORIGINS",
        "ADMIN_TELEGRAM_IDS",
        "TRANSCODE_QUALITIES",
        "WAF_BLOCK_SECONDS",
        "WAF_WHITELIST_IPS",
        mode="before",
    )
    @classmethod
    def _coerce_list(cls, value):
        """Accept a JSON array, a comma-separated string, or a single value.

        A production `.env` is often written by hand, so `["a","b"]`, `a,b` and `a`
        must all work — a strict JSON-only parser breaks startup on a typo.
        """
        if value is None or isinstance(value, (list, tuple)):
            return value
        if not isinstance(value, str):
            return value

        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("[") and raw.endswith("]"):
            import json

            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, list) else [parsed]
            except ValueError:
                # Not valid JSON (e.g. unquoted values) -> fall through to split.
                raw = raw[1:-1]
        items = [item.strip().strip("'\"") for item in raw.split(",") if item.strip()]
        # NoDecode disables pydantic's own coercion, so numeric lists are cast here.
        casted = []
        for item in items:
            try:
                casted.append(int(item))
            except (TypeError, ValueError):
                casted.append(item)
        return casted

    @property
    def is_production(self) -> bool:
        return self.ENV.lower() in {"production", "prod"}

    @property
    def requires_https(self) -> bool:
        """HTTPS is mandatory in production; other envs may run over plain HTTP
        (local development, a staging box without a certificate yet)."""
        return self.is_production

    @property
    def media_dir(self) -> Path:
        return self.STORAGE_DIR

    def ensure_dirs(self) -> None:
        for name in ("movies", "series", "posters", "advertisements", "thumbnails", "temp", "receipts", "hls"):
            (self.STORAGE_DIR / name).mkdir(parents=True, exist_ok=True)
        self.BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # startup validation — fail fast, never print the secret itself
    # ------------------------------------------------------------------
    def validate_for_startup(self) -> list:
        """Return a list of fatal configuration problems (empty = OK).

        Secrets are never echoed: only the variable name and the reason.
        """
        problems: list = []

        placeholder_markers = (
            "change-me",
            "changeme",
            "please-set",
            "dev-only",
            "example",
            "your-secret",
            "test-secret",
        )
        key = (self.SECRET_KEY or "").strip()
        if not key:
            problems.append("SECRET_KEY is empty")
        elif len(key) < 32:
            problems.append("SECRET_KEY is shorter than 32 characters")
        elif any(marker in key.lower() for marker in placeholder_markers):
            problems.append("SECRET_KEY still contains a placeholder value")

        if self.is_production:
            if not self.BOT_TOKEN:
                problems.append("BOT_TOKEN is required in production")
            elif ":" not in self.BOT_TOKEN:
                problems.append("BOT_TOKEN has an invalid format")
            if self.DEBUG:
                problems.append("DEBUG must be false in production")
            if self.BOOTSTRAP_PUBLIC_DOCS:
                problems.append("BOOTSTRAP_PUBLIC_DOCS must be false in production")
            if self.DATABASE_URL.startswith("sqlite"):
                problems.append("SQLite is not supported in production; use PostgreSQL")

        if self.requires_https:
            if not self.WEBAPP_URL.startswith("https://"):
                problems.append("WEBAPP_URL must use https:// (set ENV=development/staging to test over HTTP)")
            for origin in self.ALLOWED_ORIGINS + [self.WEBAPP_URL]:
                if not origin.startswith("https://"):
                    problems.append(f"non-HTTPS origin configured: {origin}")
                    break

        if self.FIRST_ADMIN_PASSWORD is not None and len(self.FIRST_ADMIN_PASSWORD) < 12:
            problems.append("FIRST_ADMIN_PASSWORD is shorter than 12 characters")

        return problems

    def assert_startup_ready(self) -> None:
        problems = self.validate_for_startup()
        if problems:
            joined = "\n  - ".join(problems)
            raise RuntimeError(
                "Insecure/incomplete configuration — refusing to start:\n  - " + joined
                + "\nSee .env.example (no secrets are printed here)."
            )


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings


settings = get_settings()
