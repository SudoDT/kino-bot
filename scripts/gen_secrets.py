#!/usr/bin/env python
"""Generate strong secrets for the .env file.

Usage:  python scripts/gen_secrets.py
"""
from __future__ import annotations

import secrets


def main() -> None:
    print("SECRET_KEY=" + secrets.token_urlsafe(64))
    print("# Optional, for payment credential encryption:")
    try:
        from cryptography.fernet import Fernet

        print("FERNET_KEY=" + Fernet.generate_key().decode())
    except ImportError:
        print("# install cryptography to generate FERNET_KEY")
    print("# Database password suggestion:")
    print("# DB_PASSWORD=" + secrets.token_hex(16))


if __name__ == "__main__":
    main()
