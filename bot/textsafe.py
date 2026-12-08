"""User-text helpers shared by every bot handler.

Telegram renders `parse_mode="HTML"` on all messages, so any user-controlled
string (deep-link payload, full name, support message) must be escaped first.
Otherwise a crafted `</b><a href="...">` breaks formatting or injects links.
"""
from __future__ import annotations

import html
import re

# Telegram allows a limited HTML subset; escaping < > & " covers all of it.
def escape_html(value: str | None, *, limit: int = 200) -> str:
    """Escape user text for parse_mode=HTML and bound its length."""
    if value is None:
        return ""
    text = str(value)
    if len(text) > limit:
        text = text[:limit] + "…"
    return html.escape(text, quote=True)


# Referral / deep-link payloads: letters, digits and dash/underscore only.
START_PAYLOAD_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def sanitize_start_payload(payload: str | None) -> str | None:
    """Validate a `?start=` / `?ref=` value before echoing it into HTML."""
    if not payload:
        return None
    candidate = payload.strip()
    return candidate if START_PAYLOAD_RE.match(candidate) else None
