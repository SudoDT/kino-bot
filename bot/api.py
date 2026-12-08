"""Minimal backend client for the bot (read-only + bot-secret endpoints).

Guarantees:
  * short timeouts and bounded retry with backoff (the event loop never blocks)
  * response bodies are never written to the log (they may contain user data)
  * every machine-to-machine call carries the shared `X-Bot-Secret` header
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

import httpx

from config import bot_settings

logger = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(15.0, connect=5.0)
MAX_ATTEMPTS = 3
BACKOFF_BASE = 0.5


def _headers(token: Optional[str] = None) -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if bot_settings.BOT_API_SECRET:
        headers["X-Bot-Secret"] = bot_settings.BOT_API_SECRET
    return headers


async def _request(
    method: str, path: str, *, payload: Optional[dict] = None, token: Optional[str] = None
) -> Optional[Any]:
    url = f"{bot_settings.api_base}{path}"

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                response = await client.request(
                    method, url, json=payload, headers=_headers(token)
                )
        except httpx.TimeoutException:
            logger.warning("API %s %s timed out (attempt %s)", method, path, attempt)
        except httpx.HTTPError as exc:
            logger.warning("API %s %s failed: %s", method, path, type(exc).__name__)
        else:
            if response.status_code < 400:
                if response.status_code == 204:
                    return {}
                try:
                    return response.json()
                except ValueError:
                    return {}

            # 4xx are our own mistakes — retrying will not help.
            if 400 <= response.status_code < 500:
                logger.warning(
                    "API %s %s -> %s (%s)",
                    method,
                    path,
                    response.status_code,
                    _error_code(response),
                )
                return None

            logger.warning("API %s %s -> %s (retryable)", method, path, response.status_code)

        if attempt < MAX_ATTEMPTS:
            await asyncio.sleep(BACKOFF_BASE * (2 ** (attempt - 1)))

    return None


def _error_code(response: httpx.Response) -> str:
    """Extract only the machine code — never the body (it may contain PII)."""
    try:
        data = response.json()
        return str(data.get("code", "unknown"))[:40]
    except ValueError:
        return "non_json"


async def post(path: str, payload: dict, token: Optional[str] = None) -> Optional[dict]:
    return await _request("POST", path, payload=payload, token=token)


async def get(path: str, token: Optional[str] = None) -> Optional[Any]:
    return await _request("GET", path, token=token)


async def authenticate_init_data(init_data: str) -> Optional[dict]:
    """Exchange verified initData for an API session (server validates the hash)."""
    return await post("/auth/telegram", {"initData": init_data, "device_name": "Telegram bot"})


def format_money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so'm"
