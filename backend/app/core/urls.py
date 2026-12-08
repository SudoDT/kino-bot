"""URL validation for user/admin supplied links (SSRF + XSS protection).

Anything that ends up in an `<a href>` or in a Telegram button, or that the server
might fetch, must be `http(s)` on a public host. `javascript:`, `data:`, `file:`,
loopback and private ranges are rejected.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Optional
from urllib.parse import urlparse

# Hosts we never allow a redirect/button to point at.
_BLOCKED_SCHEMES = {"javascript", "data", "file", "ftp", "gopher", "ws", "wss", "blob"}
_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "metadata.google.internal"}
_ALLOWED_SCHEMES = {"http", "https"}


class UnsafeUrlError(ValueError):
    pass


def _is_private_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_public_url(value: Optional[str], *, allow_empty: bool = True) -> Optional[str]:
    """Validate an admin/user supplied URL or raise `UnsafeUrlError`.

    Returns the normalised URL (or None when empty and `allow_empty`).
    """
    if value is None or not str(value).strip():
        if allow_empty:
            return None
        raise UnsafeUrlError("URL is required")

    raw = str(value).strip()
    if len(raw) > 512:
        raise UnsafeUrlError("URL exceeds 512 characters")
    if any(ch in raw for ch in ("\n", "\r", "\t", "\x00")):
        raise UnsafeUrlError("URL contains control characters")

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()

    if scheme in _BLOCKED_SCHEMES:
        raise UnsafeUrlError(f"scheme '{scheme}' is not allowed")
    if scheme not in _ALLOWED_SCHEMES:
        raise UnsafeUrlError("only http(s) URLs are allowed")
    if not parsed.netloc:
        raise UnsafeUrlError("URL has no host")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeUrlError("URL has no host")
    if host in _BLOCKED_HOSTNAMES:
        raise UnsafeUrlError("internal hostnames are not allowed")
    if _is_private_ip(host):
        raise UnsafeUrlError("private/loopback addresses are not allowed")

    # A literal IP is already checked; a *hostname* could resolve to an internal IP
    # (DNS rebinding). We resolve once and reject private answers — the caller only
    # ever hands these URLs to a browser/Telegram, never fetches them server-side.
    if not _looks_like_ip(host):
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror:
            # Not resolvable: allow (it may be a link the user opens later), but it
            # cannot be used for SSRF because we never fetch it.
            infos = []
        for info in infos:
            candidate = info[4][0]
            if _is_private_ip(candidate):
                raise UnsafeUrlError("host resolves to a private address")

    return raw


def _looks_like_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False
