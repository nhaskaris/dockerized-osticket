import urllib.parse

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from api import sso
from osticket.models import Config, Plugin, PluginInstance
from tests import factories as f
from tests.test_signin import require_2fa

pytestmark = pytest.mark.django_db
ID = {"sub": "1", "email": "sam@example.com"}


def idp(target='{"all":"Agents and End Users"}', flags=1, active=1, secret="s3cret"):  # noqa: S107
    plugin = Plugin.objects.create(name="Oauth2 Client", install_path="plugins/auth-oauth2.phar", isphar=1, isactive=active, installed=timezone.now())
    inst = PluginInstance.objects.create(plugin=plugin, flags=flags, name="Keycloak", created=timezone.now())
    ns = f"plugin.{plugin.pk}.instance.{inst.pk}"
    for k, v in {"auth_target": target, "auth_name": "Keycloak", "clientId": "osticket", "clientSecret": secret, "scopes": "openid,profile,email",
                 "urlAuthorize": "https://idp.test/auth", "urlAccessToken": "https://idp.test/token", "urlResourceOwnerDetails": "https://idp.test/userinfo",
                 "attr_username": "email", "attr_email": "email"}.items():
        Config.objects.create(namespace=ns, key=k, value=v, updated=timezone.now())
    return inst


@pytest.fixture
def provider(monkeypatch):
    inst = idp()
    calls = []
    monkeypatch.setattr(sso, "_post", lambda url, form: calls.append(("post", url, form)) or {"access_token": "tok"})
    monkeypatch.setattr(sso, "_get", lambda url, token: calls.append(("get", url, token)) or dict(ID))
    inst.calls = calls
    return inst


def begin(c, inst):
    r = c.get(f"/api/v1/auth/external/{inst.pk}/start")
    assert r.status_code == 302
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r["Location"]).query))
    return r["Location"], q


def test_providers_are_listed_only_when_enabled_and_for_agents():
    assert APIClient().get("/api/v1/auth/external").json() == {"providers": []}
    inst = idp()
    assert [p["name"] for p in APIClient().get("/api/v1/auth/external").json()["providers"]] == ["Keycloak"]
    PluginInstance.objects.filter(pk=inst.pk).update(flags=0)
    assert APIClient().get("/api/v1/auth/external").json()["providers"] == []
    idp(target='{"user":"End Users"}')
    assert APIClient().get("/api/v1/auth/external").json()["providers"] == []


def test_start_sends_the_browser_to_the_provider_with_state_and_pkce(provider):
    url, q = begin(APIClient(), provider)
    assert url.startswith("https://idp.test/auth?")
    assert q["client_id"] == "osticket" and q["response_type"] == "code" and q["scope"] == "openid profile email"
    assert q["redirect_uri"].endswith(f"/api/v1/auth/external/{provider.pk}/callback") and q["code_challenge_method"] == "S256"


def test_a_good_callback_signs_the_matching_agent_in(provider):
    f.staff("sam", f.dept(), email="sam@example.com")
    c = APIClient()
    _, q = begin(c, provider)
    r = c.get(f"/api/v1/auth/external/{provider.pk}/callback", {"code": "abc", "state": q["state"]})
    assert r.status_code == 302 and r["Location"] == "/scp/"
    post = provider.calls[0]
    assert post[1] == "https://idp.test/token" and post[2]["code"] == "abc" and post[2]["client_secret"] == "s3cret" and post[2]["code_verifier"]
    assert c.get("/api/v1/me").json()["email"] == "sam@example.com"


def test_a_wrong_state_or_a_provider_error_is_refused(provider):
    f.staff("sam", f.dept(), email="sam@example.com")
    c = APIClient()
    begin(c, provider)
    r = c.get(f"/api/v1/auth/external/{provider.pk}/callback", {"code": "abc", "state": "forged"})
    assert r["Location"] == "/scp/login.php?sso=error" and provider.calls == []
    begin(c, provider)
    assert c.get(f"/api/v1/auth/external/{provider.pk}/callback", {"error": "access_denied"})["Location"].endswith("sso=error")
    assert c.get("/api/v1/me").status_code == 401


def test_the_state_can_be_used_only_once(provider):
    f.staff("sam", f.dept(), email="sam@example.com")
    c = APIClient()
    _, q = begin(c, provider)
    url = f"/api/v1/auth/external/{provider.pk}/callback"
    c.get(url, {"code": "abc", "state": q["state"]})
    assert c.get(url, {"code": "abc", "state": q["state"]})["Location"].endswith("sso=error")


def test_an_unknown_or_disabled_agent_is_denied(provider):
    s = f.staff("sam", f.dept(), email="sam@example.com")
    from osticket.models import Staff
    Staff.objects.filter(pk=s.pk).update(isactive=False)
    c = APIClient()
    _, q = begin(c, provider)
    assert c.get(f"/api/v1/auth/external/{provider.pk}/callback", {"code": "x", "state": q["state"]})["Location"].endswith("sso=denied")
    assert c.get("/api/v1/me").status_code == 401


def test_the_provider_being_down_is_an_error_not_a_crash(provider, monkeypatch):
    import urllib.error
    def boom(*a):
        raise urllib.error.URLError("down")
    monkeypatch.setattr(sso, "_post", boom)
    c = APIClient()
    _, q = begin(c, provider)
    assert c.get(f"/api/v1/auth/external/{provider.pk}/callback", {"code": "x", "state": q["state"]})["Location"].endswith("sso=error")


def test_an_agent_with_two_factor_is_asked_for_the_code(provider):
    from tests.test_signin import app_2fa
    s = f.staff("sam", f.dept(), email="sam@example.com")
    app_2fa(s)
    c = APIClient()
    _, q = begin(c, provider)
    r = c.get(f"/api/v1/auth/external/{provider.pk}/callback", {"code": "x", "state": q["state"]})
    assert r["Location"] == "/scp/login.php?sso=code" and c.get("/api/v1/me").status_code == 401


def test_a_required_but_missing_second_factor_limits_the_session_to_its_setup(provider, settings):
    require_2fa(True)
    f.staff("sam", f.dept(), email="sam@example.com")
    c = APIClient()
    _, q = begin(c, provider)
    c.get(f"/api/v1/auth/external/{provider.pk}/callback", {"code": "x", "state": q["state"]})
    assert c.get("/api/v1/me").json()["two_factor"]["setup_required"] is True
    assert c.get("/api/v1/tickets").status_code == 403
