import pytest
from django.db import connection
from django.test import Client


def test_healthz_is_public_and_json():
    response = Client().get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_readyz_ok_with_database():
    response = Client().get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_readyz_unavailable_when_database_is_down(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database down")

    monkeypatch.setattr(connection, "cursor", broken)
    response = Client().get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def test_health_checks_only_accept_get():
    assert Client().post("/healthz").status_code == 405


def test_security_headers_are_sent():
    response = Client().get("/healthz")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"
    assert response["Referrer-Policy"] == "same-origin"


def test_unknown_paths_are_404_json_free_of_debug_info():
    response = Client().get("/nope")
    assert response.status_code == 404
    assert b"Traceback" not in response.content
