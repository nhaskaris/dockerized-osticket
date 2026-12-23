import time
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from api import security
from osticket.models import Config, Staff, Syslog

from . import factories as f

pytestmark = pytest.mark.django_db


def setting(key, value):
    Config.objects.update_or_create(namespace="core", key=key, defaults={"value": value, "updated": timezone.now()})


@pytest.fixture
def client_factory():
    return APIClient


def sign_in(client, password=None, **extra):
    return client.post("/api/v1/auth/sessions", {"username": "ann", "password": password or f.PASSWORD}, format="json", **extra)


@pytest.fixture
def ann(db):
    return f.staff("ann", f.dept())


def test_access_list_refuses_other_addresses_on_the_side_it_names(client_factory, ann):
    setting("acl", "10.0.0.1, 10.0.0.2")
    for applies, staff_code, portal_blocked in (("0", 201, False), ("2", 201, True), ("3", 403, False), ("1", 403, True)):
        setting("acl_backend", applies)
        c = client_factory()
        assert sign_in(c, REMOTE_ADDR="10.9.9.9").status_code == staff_code, applies
        portal = client_factory().get("/api/v1/portal/session", REMOTE_ADDR="10.9.9.9")
        assert (portal.status_code == 403) == portal_blocked, applies
    assert sign_in(client_factory(), REMOTE_ADDR="10.0.0.2").status_code == 201


def test_a_session_bound_to_its_address(client_factory, ann):
    setting("staff_ip_binding", "1")
    c = client_factory()
    assert sign_in(c, REMOTE_ADDR="10.0.0.1").status_code == 201
    assert c.get("/api/v1/me", REMOTE_ADDR="10.0.0.1").status_code == 200
    assert c.get("/api/v1/me", REMOTE_ADDR="10.0.0.2").status_code == 401


@pytest.mark.parametrize("key", ["staff_session_timeout", "staff_session_max_lifetime"])
def test_session_limits(client_factory, ann, key, monkeypatch):
    setting(key, "10")
    c = client_factory()
    assert sign_in(c).status_code == 201
    assert c.get("/api/v1/me").status_code == 200
    later = time.time() + 11 * 60
    monkeypatch.setattr(security.time, "time", lambda: later)
    assert c.get("/api/v1/me").status_code == 401


def test_failed_sign_ins_reach_the_system_log(client_factory, ann):
    setting("staff_max_logins", "4")
    c = client_factory()
    for _ in range(5):
        sign_in(c, "wrong-password-here")
    titles = list(Syslog.objects.values_list("title", flat=True))
    assert "Failed agent login attempt (ann)" in titles and "Excessive login attempts (ann)" in titles


def test_an_expired_password_must_be_changed(client_factory, ann):
    setting("passwd_reset_period", "1")
    Staff.objects.filter(pk=ann.pk).update(passwdreset=timezone.now() - timedelta(days=40))
    c = client_factory()
    assert sign_in(c).status_code == 201
    assert c.get("/api/v1/tickets/table").json()["type"].endswith("/password-change-required")
