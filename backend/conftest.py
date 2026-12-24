import pytest
from django.apps import apps
from django.db import connection


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """The osTicket models are managed = False, so Django does not create their tables. For the tests they
    are created from the models in the throwaway SQLite database (the shape of the real tables is checked
    separately against tests/fixtures/osticket-schema.sql)."""
    with django_db_blocker.unblock(), connection.schema_editor() as editor:
        for model in apps.get_app_config("osticket").get_models():
            editor.create_model(model)


@pytest.fixture(autouse=True)
def no_release_lookup(monkeypatch):
    """The clean-up jobs look for a newer release; tests do not call out."""
    from api import admin_system

    monkeypatch.setattr(admin_system, "_fetch", lambda url: (None, "No response"))


@pytest.fixture(autouse=True)
def clear_request_counters():
    """The per-client request limits live in the cache; every test starts with an empty one."""
    from django.core.cache import cache

    cache.clear()
