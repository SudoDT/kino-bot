"""Centralised logging for KinoBot.

Every component writes into **one** tree so an operator has a single place to
look::

    /var/log/kinobot/logs/
    ├── auth/          login, initData, refresh, logout
    ├── menu/          bot menu clicks, navigation, admin panel usage
    ├── api/           HTTP access + slow requests
    ├── admin/         admin actions, plan/content changes
    ├── security/      risk decisions, replay, geo/camera checks
    ├── payments/      top-ups, receipts, webhooks
    ├── bot/           aiogram lifecycle + handler errors
    └── errors/        anything unhandled, mirrored for alerting

Design notes
------------
* **Rotating by size**, so a busy day cannot fill the disk.
* **JSON lines** for machine reading, plus a human line for ``tail -f``.
* Secrets are never formatted into a message: helpers mask tokens.
* :func:`install` is idempotent and safe to call from both API and bot.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Optional

LOG_ROOT = Path(os.getenv("KINOBOT_LOG_DIR", "/var/log/kinobot/logs"))

# channel -> sub-folder
CHANNELS: Dict[str, str] = {
    "auth": "auth",
    "menu": "menu",
    "api": "api",
    "admin": "admin",
    "security": "security",
    "payments": "payments",
    "bot": "bot",
    "errors": "errors",
}

MAX_BYTES = 20 * 1024 * 1024   # 20 MB per file
BACKUP_COUNT = 14              # keep two weeks of rotations

_MASK = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|"
    r"initdata|hash|signature|cookie)['\"]?\s*[:=]\s*['\"]?([^\s'\",;&}]{4,})"
)


def mask(text: str) -> str:
    """Blank out anything that looks like a credential."""
    if not text:
        return ""

    def _sub(match: re.Match) -> str:
        key, value = match.group(1), match.group(2)
        keep = value[:2] if len(value) > 8 else ""
        return f"{key}=<redacted:{keep}***>"

    return _MASK.sub(_sub, str(text))


def _day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


class JsonLineFormatter(logging.Formatter):
    """One JSON object per line — easy to grep, ship and aggregate."""

    def __init__(self, channel: str) -> None:
        super().__init__()
        self.channel = channel

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "channel": self.channel,
            "level": record.levelname,
            "logger": record.name,
            "message": mask(record.getMessage()),
        }
        extra = getattr(record, "ctx", None)
        if isinstance(extra, dict):
            payload.update(
                {k: (mask(v) if isinstance(v, str) else v) for k, v in extra.items()}
            )
        if record.exc_info:
            payload["exc"] = mask(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class HumanFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return f"{ts} | {record.levelname:<8} | {record.name} | {mask(record.getMessage())}"


def _handler(path: Path, formatter: logging.Formatter) -> RotatingFileHandler:
    handler = RotatingFileHandler(
        path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
    )
    handler.setFormatter(formatter)
    return handler


_installed = False


def install() -> None:
    """Create the tree and attach file handlers to the ``kinobot.*`` loggers."""
    global _installed
    if _installed:
        return
    _installed = True

    available = True
    try:
        _ensure(LOG_ROOT)
    except OSError:
        available = False  # read-only FS: console logging only

    day = _day()

    for channel, folder in CHANNELS.items():
        if not available:
            break
        directory = _ensure(LOG_ROOT / folder)
        logger = logging.getLogger(f"kinobot.{channel}")
        logger.setLevel(logging.DEBUG if channel == "api" else logging.INFO)
        logger.propagate = False
        if logger.handlers:
            continue

        ok = _handler(directory / f"success-{day}.log", JsonLineFormatter(channel))
        ok.setLevel(logging.DEBUG)
        logger.addHandler(ok)

        if channel != "api":
            bad = _handler(directory / f"errors-{day}.log", JsonLineFormatter(channel))
            bad.setLevel(logging.WARNING)
            logger.addHandler(bad)

        # Human copy so `tail -f` works without jq
        human = _handler(directory / f"latest-{folder}.log", HumanFormatter())
        human.setLevel(logging.INFO)
        logger.addHandler(human)

    root = logging.getLogger("kinobot")
    root.setLevel(logging.INFO)
    has_console = any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler)
        for h in root.handlers
    )
    if not has_console:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
        )
        console.setLevel(logging.INFO)
        root.addHandler(console)


# ---------------------------------------------------------------------------
# convenience helpers — every call is structured and masked
# ---------------------------------------------------------------------------
def get(channel: str) -> logging.Logger:
    """Return the logger for a channel (``auth``, ``menu``, ``api``, ...)."""
    if channel not in CHANNELS:
        channel = "errors"
    return logging.getLogger(f"kinobot.{channel}")


def event(channel: str, name: str, level: int = logging.INFO, **fields: Any) -> None:
    """Log a structured event: ``event("auth", "login_ok", user_id=5)``."""
    logger = get(channel)
    if not logger.isEnabledFor(level):
        return
    record = logger.makeRecord(logger.name, level, "(event)", 0, name, None, None)
    record.ctx = {"event": name, **fields}
    logger.handle(record)


def error(channel: str, name: str, exc: Optional[BaseException] = None, **fields: Any) -> None:
    """Log an error event with an optional traceback (mirrored to ``errors``)."""
    logger = get(channel)
    record = logger.makeRecord(
        logger.name,
        logging.ERROR,
        "(error)",
        0,
        name,
        None,
        (type(exc), exc, exc.__traceback__) if exc is not None else None,
    )
    record.ctx = {"event": name, **fields}
    logger.handle(record)

    if channel != "errors":
        mirror = get("errors")
        copy = mirror.makeRecord(
            mirror.name,
            logging.ERROR,
            "(error)",
            0,
            f"{channel}:{name}",
            None,
            (type(exc), exc, exc.__traceback__) if exc is not None else None,
        )
        copy.ctx = {"event": name, "source": channel, **fields}
        mirror.handle(copy)


# ---------------------------------------------------------------------------
# reading logs back (admin web panel + bot menu)
# ---------------------------------------------------------------------------
def tree() -> Dict[str, list]:
    """Map of channel -> log files (newest first) with size and mtime."""
    out: Dict[str, list] = {}
    if not LOG_ROOT.exists():
        return out
    for channel, folder in CHANNELS.items():
        directory = LOG_ROOT / folder
        if not directory.is_dir():
            continue
        files = []
        for path in directory.glob("*.log"):
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append({"name": path.name, "size": stat.st_size, "mtime": int(stat.st_mtime)})
        files.sort(key=lambda item: item["mtime"], reverse=True)
        out[channel] = files
    return out


def tail(
    channel: str,
    *,
    lines: int = 100,
    filename: Optional[str] = None,
    only_errors: bool = False,
) -> list:
    """Return the last ``lines`` entries of a channel (or of one file)."""
    if channel not in CHANNELS:
        return []
    directory = LOG_ROOT / CHANNELS[channel]
    if not directory.is_dir():
        return []

    if filename:
        # Never allow escaping the channel directory.
        name = Path(filename).name
        target = directory / name
        if not target.is_file():
            return []
    else:
        pattern = "errors-*.log" if only_errors else "success-*.log"
        files = sorted(directory.glob(pattern))
        if not files:
            files = sorted(directory.glob("*.log"))
        if not files:
            return []
        target = files[-1]

    count = max(1, min(int(lines), 2000))
    try:
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            buffer = fh.readlines()[-count:]
    except OSError:
        return []

    result = []
    for raw in buffer:
        raw = raw.strip()
        if not raw:
            continue
        try:
            result.append(json.loads(raw))
        except json.JSONDecodeError:
            result.append({"raw": mask(raw), "level": "INFO"})
    return result


def summary() -> Dict[str, int]:
    """Number of error entries per channel — the admin dashboard headline."""
    out: Dict[str, int] = {}
    if not LOG_ROOT.exists():
        return out
    for channel, folder in CHANNELS.items():
        directory = LOG_ROOT / folder
        if not directory.is_dir():
            continue
        total = 0
        for path in directory.glob("errors-*.log"):
            try:
                with path.open("rb") as fh:
                    total += sum(1 for _ in fh)
            except OSError:
                continue
        if total or channel == "errors":
            out[channel] = total
    return out


def search(channel: str, needle: str, *, limit: int = 100) -> list:
    """Substring search inside a channel's current day file (masked output)."""
    if not needle or channel not in CHANNELS:
        return []
    directory = LOG_ROOT / CHANNELS[channel]
    if not directory.is_dir():
        return []

    needle_lower = needle.lower()
    hits: list = []
    for path in sorted(directory.glob("*.log"), reverse=True):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    if needle_lower in raw.lower():
                        try:
                            hits.append(json.loads(raw))
                        except json.JSONDecodeError:
                            hits.append({"raw": mask(raw.strip()), "level": "INFO"})
                        if len(hits) >= limit:
                            return hits
        except OSError:
            continue
    return hits


