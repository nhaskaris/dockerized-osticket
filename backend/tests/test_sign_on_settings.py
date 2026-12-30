import pytest
from rest_framework.test import APIClient

from api import sso
from osticket.models import Config, PluginInstance
from tests import factories as f
from tests.test_signin import csrf

pytestmark = pytest.mark.django_db

GIVEN = {"name": "KeyCloak", "clientId": "desk", "clientSecret": "s3cret", "urlAuthorize": "https://id.example.org/auth",
         "urlAccessToken": "https://id.example.org/token"}


def signed_in(name, **kw):
    f.staff(name, f.dept(name), **kw)
    c = csrf(APIClient(enforce_csrf_checks=True))
    assert c.post("/api/v1/auth/sessions", {"username": name, "password": f.PASSWORD}, format="json").status_code == 201
    return csrf(c)


def test_a_provider_is_saved_and_its_secret_never_returned():
    c = signed_in("boss", isadmin=1)
    made = c.post("/api/v1/sign-on", GIVEN, format="json")
    assert made.status_code == 201 and "s3cret" not in made.content.decode()
    pk = made.json()["id"]
    assert made.json()["verify_email"] is True and made.json()["has_secret"]
    changed = c.put(f"/api/v1/sign-on/{pk}", {**GIVEN, "clientSecret": "", "verify_email": False}, format="json")
    assert changed.status_code == 200 and changed.json()["verify_email"] is False
    assert sso.providers("users")[0][1]["clientSecret"] == "s3cret"
    moved = {**GIVEN, "clientSecret": "", "urlAccessToken": "https://evil.example.org/token"}
    assert c.put(f"/api/v1/sign-on/{pk}", moved, format="json").status_code == 422
    assert c.delete(f"/api/v1/sign-on/{pk}").status_code == 204
    assert not PluginInstance.objects.exists() and not Config.objects.filter(key="clientId").exists()


def test_only_administrators():
    assert signed_in("plain").get("/api/v1/sign-on").status_code == 403
