import ssl
from types import SimpleNamespace

import pytest

from api import admin_ldap, ldap_auth
from api.problems import Problem

INPUT = {"name": "", "enabled": True, "servers": "ldaps://dir.uni.test", "domain": "", "tls": False, "verify_cert": True,
         "search_base": "dc=uni,dc=test", "bind_dn": "cn=search,dc=uni,dc=test", "bind_pw": "", "schema": "auto",
         "agent_sign_in": True}
STORED = {"servers": "ldaps://dir.uni.test", "domain": "", "tls": "0", "bind_dn": "cn=search,dc=uni,dc=test", "bind_pw": "$x"}


@pytest.fixture
def saved(monkeypatch):
    monkeypatch.setattr(admin_ldap, "_stored", lambda instance: STORED)
    monkeypatch.setattr(ldap_auth, "_settings", lambda instance: {"bind_pw": "stored-password"})


def password(**changes):
    data = INPUT | changes
    return admin_ldap._password(data, admin_ldap._clean(data), SimpleNamespace(pk=1))


def test_the_stored_password_is_kept_while_the_connection_is_the_same(saved):
    assert password() == "stored-password"
    assert password(name="Renamed", search_base="ou=people,dc=uni,dc=test") == "stored-password"


@pytest.mark.parametrize("changes", [
    {"servers": "ldap://elsewhere.example"}, {"domain": "elsewhere.example"}, {"tls": True}, {"verify_cert": False},
    {"bind_dn": "cn=other,dc=uni,dc=test"},
])
def test_the_stored_password_is_never_sent_anywhere_new(saved, changes):
    with pytest.raises(Problem) as refused:
        password(**changes)
    assert "bind_pw" in refused.value.extra["errors"]
    assert password(**changes, bind_pw="typed") == "typed"


def test_no_account_means_no_password(saved):
    assert password(bind_dn="", bind_pw="typed") == ""


@pytest.mark.parametrize("changes", [
    {"servers": "http://dir.uni.test"}, {"servers": "dir.uni.test:abc"}, {"servers": "", "domain": ""},
    {"search_base": "", "domain": ""},
])
def test_settings_that_cannot_work_are_refused(changes):
    with pytest.raises(Problem):
        admin_ldap._clean(INPUT | changes)


def test_servers_may_be_separated_by_commas():
    assert admin_ldap._clean(INPUT | {"servers": "a.test:389, ldaps://b.test"})["servers"] == "a.test:389 ldaps://b.test"


@pytest.mark.parametrize(("setting", "expected"), [(None, ssl.CERT_REQUIRED), ("1", ssl.CERT_REQUIRED), ("0", ssl.CERT_NONE)])
def test_the_certificate_is_checked_unless_switched_off(setting, expected):
    values = {} if setting is None else {"verify_cert": setting}
    connection = ldap_auth._open(values, "dir.uni.test", None, True)
    assert connection.server.tls.validate == expected


def test_choices_stored_by_php_are_read():
    assert ldap_auth.choice('{"msad":"Microsoft Active Directory"}') == "msad"
    assert ldap_auth.choice("2307") == "2307"
    assert ldap_auth.choice(None) == ""


@pytest.mark.parametrize(("attributes", "name"), [
    ({"givenName": ["Anna"], "sn": ["Test"], "cn": ["x"]}, "Anna Test"),
    ({"sn": ["Deep"], "cn": ["Bill Deep"]}, "Bill Deep"),
    ({"sn": ["Deep"]}, "Deep"),
])
def test_a_directory_entry_is_named_in_full(attributes, name):
    assert ldap_auth._person(SimpleNamespace(entry_attributes_as_dict=attributes))["name"] == name
