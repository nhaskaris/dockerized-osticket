"""Settings for the test run: no external services, nothing read from the environment."""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-not-a-secret")
os.environ.setdefault("DB_NAME", "test")
os.environ.setdefault("DB_USER", "test")
os.environ.setdefault("DB_PASSWORD", "test")

from .settings import *  # noqa: E402,F403,S105

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
SECURE_SSL_REDIRECT = False
PASSWORD_HASHERS = ["tests.fast_hashers.FastArgon2PasswordHasher"]  # Argon2, but cheap enough for a test run
