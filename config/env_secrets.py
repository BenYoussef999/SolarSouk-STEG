"""One place for secrets that have a public dev default.

Outside a local demo (DJANGO_DEBUG != 1) a missing secret is a hard error instead of silently
falling back to a value that anyone reading the repository already knows.
"""
import os


def get_secret(name: str, dev_default: str) -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    if os.getenv("DJANGO_DEBUG", "0") == "1":
        return dev_default
    raise RuntimeError(f"{name} is not set. Set it in .env (or DJANGO_DEBUG=1 for a local demo).")
