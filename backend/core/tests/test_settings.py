import importlib
import os

import pytest
from django.core.exceptions import ImproperlyConfigured


def test_secret_key_is_required(monkeypatch):
    monkeypatch.delenv("DJANGO_SECRET_KEY", raising=False)
    import config.settings as settings

    with pytest.raises(ImproperlyConfigured):
        importlib.reload(settings)
    monkeypatch.setenv("DJANGO_SECRET_KEY", os.environ.get("DJANGO_SECRET_KEY", "x"))


def test_production_defaults_are_secure(monkeypatch):
    monkeypatch.setenv("DJANGO_SECRET_KEY", "k" * 50)
    monkeypatch.delenv("DJANGO_DEBUG", raising=False)
    import config.settings as settings

    s = importlib.reload(settings)
    assert s.DEBUG is False
    assert s.SESSION_COOKIE_SECURE is True and s.CSRF_COOKIE_SECURE is True
    assert s.SECURE_SSL_REDIRECT is True
    assert s.SECURE_HSTS_SECONDS >= 31536000
    assert s.REST_FRAMEWORK["DEFAULT_PERMISSION_CLASSES"] == ["rest_framework.permissions.IsAuthenticated"]
