from types import SimpleNamespace

import pytest
from django.utils import timezone
from ldap3 import MOCK_SYNC, Connection
from rest_framework.test import APIClient

from api import ldap_auth
from osticket.models import Config, Plugin, PluginInstance, Staff
from tests import factories as f
from tests.test_mail import client
from tests.test_signin import csrf

pytestmark = pytest.mark.django_db
BASE = "dc=example,dc=com"
USERS = {  # dn -> (attributes, password)
    f"uid=sam,{BASE}": ({"objectClass": ["inetOrgPerson"], "uid": "sam", "mail": "sam@example.com"}, "dirpass"),
    f"cn=Pat Lee,ou=People,{BASE}": ({"objectClass": ["inetOrgPerson"], "uid": "pat", "mail": "pat@example.com"}, "patpass"),
    f"cn=search,{BASE}": ({"objectClass": ["person"], "cn": "search"}, "searchpw"),
}


@pytest.fixture
def directory(monkeypatch):
    plugin = Plugin.objects.create(name=ldap_auth.PLUGIN, install_path="plugins/auth-ldap.phar", isphar=1, isactive=1, installed=timezone.now())
    inst = PluginInstance.objects.create(plugin=plugin, flags=1, name="Corporate LDAP", created=timezone.now())
    ns = f"plugin.{plugin.pk}.instance.{inst.pk}"
    for k, v in {"servers": "ldap.example.com:389", "search_base": BASE, "schema": "2307", "bind_dn": f"cn=search,{BASE}",
                 "bind_pw": "searchpw", "auth-staff": "1"}.items():
        Config.objects.create(namespace=ns, key=k, value=v, updated=timezone.now())

    def mock(server, user=None, password=None, **kw):
        conn = Connection(server, user=user, password=password, client_strategy=MOCK_SYNC)
        for dn, (attrs, pw) in USERS.items():
            conn.strategy.add_entry(dn, {**attrs, "userPassword": pw})
        return conn

    monkeypatch.setattr(ldap_auth, "Connection", mock)
    return inst


def ldap_agent(username="sam", **kw):
    return f.staff(username, f.dept(), backend="ldap", **kw)


def sign_in(user, pw):
    return csrf(APIClient(enforce_csrf_checks=True)).post("/api/v1/auth/sessions", {"username": user, "password": pw}, format="json")


def test_an_ldap_agent_signs_in_with_the_directory_password(directory):
    ldap_agent("sam")
    assert sign_in("sam", "dirpass").status_code == 201


def test_the_local_hash_is_not_used_for_an_ldap_agent(directory):
    ldap_agent("sam")
    assert sign_in("sam", f.PASSWORD).status_code == 401


def test_a_wrong_password_is_refused(directory):
    ldap_agent("sam")
    assert sign_in("sam", "nope").status_code == 401


def test_a_dn_that_the_template_does_not_give_is_found_with_the_search_account(directory):
    ldap_agent("pat")
    assert sign_in("pat", "patpass").status_code == 201


def test_a_user_in_the_directory_but_not_in_the_help_desk_is_refused(directory):
    assert sign_in("sam", "dirpass").status_code == 401


def test_a_disabled_agent_is_refused_even_with_the_right_password(directory):
    s = ldap_agent("sam")
    Staff.objects.filter(pk=s.pk).update(isactive=False)
    assert sign_in("sam", "dirpass").status_code == 401


def test_the_directory_being_unreachable_is_a_refusal_not_a_crash(directory, monkeypatch):
    from ldap3.core.exceptions import LDAPSocketOpenError

    def down(*a, **k):
        raise LDAPSocketOpenError("down")

    monkeypatch.setattr(ldap_auth, "Connection", down)
    ldap_agent("sam")
    assert sign_in("sam", "dirpass").status_code == 401


def test_an_empty_password_and_filter_characters_do_not_get_in(directory):
    ldap_agent("sam")
    assert ldap_auth.verify("sam", "") is False
    assert ldap_auth.verify("*", "dirpass") is False
    assert ldap_auth.verify("sam)(uid=*", "dirpass") is False


def test_no_configured_directory_means_no_ldap_sign_in():
    ldap_agent("sam")
    assert sign_in("sam", "dirpass").status_code == 401


def test_other_external_backends_are_still_not_supported_here():
    f.staff("sam", f.dept(), backend="oauth2:10")
    r = sign_in("sam", f.PASSWORD)
    assert r.status_code == 403 and r.json()["type"].endswith("sign-in-not-supported")


def test_a_user_is_found_in_the_directory_and_imported(directory):
    agent = f.staff("ann", f.dept(), permissions='{"user.dir": 1, "user.create": 1}')
    api = client(agent)
    found = api.get("/api/v1/users/directory?q=example").json()
    assert found["available"] and sorted(p["email"] for p in found["results"]) == ["pat@example.com", "sam@example.com"]
    created = api.post("/api/v1/users/directory", {"email": "sam@example.com"}, format="json")
    assert created.status_code == 201, created.content
    assert api.get("/api/v1/users/directory?q=sam").json()["results"][0]["exists"]
    assert api.post("/api/v1/users/directory", {"email": "sam@example.com"}, format="json").status_code == 422
    assert api.post("/api/v1/users/directory", {"email": "no@example.com"}, format="json").status_code == 422


@pytest.mark.parametrize("raw, schema", [({"supportedCapabilities": [b"1.2.840.113556.1.4.800"]}, "msad"), ({}, "2307")])
def test_active_directory_is_recognised_by_its_capabilities(raw, schema):
    conn = SimpleNamespace(server=SimpleNamespace(info=SimpleNamespace(raw=raw, other={})))
    assert ldap_auth._schema({"schema": "auto"}, conn) == schema


def test_the_test_button_searches_active_directory_with_a_valid_filter(directory, monkeypatch):
    monkeypatch.setattr(ldap_auth, "_schema", lambda values, conn: "msad")
    steps = ldap_auth.check({"servers": "ldap.example.com", "search_base": BASE, "bind_dn": f"cn=search,{BASE}", "bind_pw": "searchpw"})
    assert not any("filter" in s["text"] for s in steps)
