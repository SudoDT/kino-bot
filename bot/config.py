"""Bot configuration (reads the same .env as the backend)."""
from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class BotSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(BASE_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    BOT_TOKEN: str = ""
    WEBAPP_URL: str = "https://kinobot.example.com"
    BACKEND_URL: str = "http://127.0.0.1:8000"
    API_V1_PREFIX: str = "/api/v1"
    SUPPORT_URL: str = "https://t.me/kinobot_support"
    CHANNEL_URL: str = "https://t.me/kinobot_kanal"
    SUPPORT_CHAT_ID: int = 0
    # Immutable numeric ids only — usernames change and must never be trusted.
    ADMIN_TELEGRAM_IDS: list[int] = Field(default_factory=list)
    # Shared secret for machine-to-machine calls to the backend (X-Bot-Secret).
    BOT_API_SECRET: str = ""
    # Anti-flood: messages allowed per user inside THROTTLE_WINDOW seconds.
    THROTTLE_RATE: float = 0.5
    THROTTLE_BURST: int = 5

    @property
    def api_base(self) -> str:
        return f"{self.BACKEND_URL.rstrip('/')}{self.API_V1_PREFIX}"

    def validate_for_startup(self) -> list:
        """Fatal problems the bot must not start with (names only, no values)."""
        problems: list[str] = []
        token = (self.BOT_TOKEN or "").strip()
        if not token:
            problems.append("BOT_TOKEN is empty")
        elif ":" not in token or not token.split(":", 1)[1]:
            problems.append("BOT_TOKEN has an invalid format")
        elif any(m in token.lower() for m in ("dev-", "test-", "change", "example")):
            problems.append("BOT_TOKEN looks like a placeholder")

        if not self.BACKEND_URL.startswith(("http://127.0.0.1", "http://localhost", "https://")):
            problems.append("BACKEND_URL must be localhost or https")
        return problems

    def startup_warnings(self) -> list:
        """Non-fatal issues: the bot runs, but a feature is degraded."""
        warnings: list[str] = []
        if self.SUPPORT_CHAT_ID == 0:
            warnings.append(
                "SUPPORT_CHAT_ID is not set: payment receipts and support tickets "
                "cannot be forwarded to a chat (the WebApp upload path still works)"
            )
        if not self.BOT_API_SECRET:
            warnings.append(
                "BOT_API_SECRET is empty: receipts reported by the bot will be rejected "
                "by POST /api/v1/support/tickets"
            )
        return warnings


bot_settings = BotSettings()
