"""Settings for the test-suite: in-memory SQLite, so tests need no Postgres/Docker."""
import os

os.environ.setdefault("DJANGO_DEBUG", "1")  # must be set before config.settings is imported
from config.settings import *  # noqa: F401,F403

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast hashing in tests only
