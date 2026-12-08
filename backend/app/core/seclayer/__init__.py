"""Security layer for the Telegram-only WebApp.

Modules
-------
* :mod:`verify`    — initData signature (HMAC-SHA256 / Ed25519) + freshness
* :mod:`replay`    — one-shot initData hashes in Redis
* :mod:`risk`      — 0..100 risk score from client + server signals
* :mod:`ratelimit` — sliding-window limits per user / IP / device
* :mod:`sessions`  — single active session + fingerprint binding
* :mod:`stepup`    — one-time bot confirmation for money/security actions
* :mod:`audit`     — structured reject logging
* :mod:`gate`      — wires the above into one decision

Everything here is server-side. The frontend may send hints, but the final
decision is always made in Python.

Import policy
-------------
This package deliberately does **not** import its submodules eagerly. Doing so
created a cycle (``gate`` -> ``audit`` -> package -> ``gate``) that made every
``import app.api.v1.auth`` take ~8 s. Submodules must be imported explicitly::

    from app.core.seclayer import verify
    from app.core.seclayer.gate import run_gate
"""
from __future__ import annotations

__all__ = [
    "audit",
    "gate",
    "ratelimit",
    "replay",
    "risk",
    "sessions",
    "stepup",
    "store",
    "verify",
]


