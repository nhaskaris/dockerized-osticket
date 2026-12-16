import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from api.clientip import client_ip
from osticket.models import Config
from tests import factories as f

pytestmark = pytest.mark.django_db
URL = "/api/v1/auth/sessions"


@pytest.fixture
def client():
    return APIClient(enforce_csrf_checks=True)


def with_csrf(client):
    token = client.get("/api/v1/auth/config").json()["csrf_token"]
    client.credentials(HTTP_X_CSRFTOKEN=token)
    return client


def sign_in(client, username="agent", password=f.PASSWORD):
    return with_csrf(client).post(URL, {"username": username, "password": password}, format="json")


def problem(response, status, code):
    assert response.status_code == status, response.content
    assert response["Content-Type"] == "application/problem+json"
    body = response.json()
    assert body["status"] == status and body["type"].endswith("/" + code), body
    return body


def test_config_hands_out_a_csrf_token_and_cookie(client):
    r = client.get("/api/v1/auth/config")
    assert r.status_code == 200 and r.json()["signed_in"] is False
    assert r.json()["csrf_token"] and "csrftoken" in r.cookies


def test_sign_in_needs_the_csrf_token(client):
    problem(client.post(URL, {"username": "agent", "password": "x"}, format="json"), 403, "forbidden")


def test_sign_in_with_an_osticket_hash_then_me_then_sign_out(client):
    f.staff("agent", f.dept("Support"))
    r = sign_in(client)
    assert r.status_code == 201 and r["Location"] == "/api/v1/auth/sessions/current"
    assert r.json()["username"] == "agent" and "passwd" not in r.json() and "password" not in r.content.decode()
    cookie = r.cookies["ost_api_session"]
    assert cookie["httponly"] and cookie["samesite"] == "Lax"
    me = client.get("/api/v1/me").json()
    assert me["id"] and me["departments"][0]["name"] == "Support"
    client.credentials(HTTP_X_CSRFTOKEN=client.get("/api/v1/auth/config").json()["csrf_token"])
    assert client.delete("/api/v1/auth/sessions/current").status_code == 204
    problem(client.get("/api/v1/me"), 401, "not-signed-in")


def test_a_y_prefixed_hash_and_the_email_address_work(client):
    f.staff("agent", f.dept(), passwd=f.php_hash(prefix=b"$2y$"))
    assert sign_in(client, "agent@example.com").status_code == 201


def test_only_the_first_72_bytes_of_the_password_count_as_in_php(client):
    f.staff("agent", f.dept(), passwd=f.php_hash("a" * 72))
    assert sign_in(client, password="a" * 90).status_code == 201


def test_wrong_password_and_unknown_user_look_the_same(client):
    f.staff("agent", f.dept())
    one = problem(sign_in(client, password="nope"), 401, "invalid-credentials")
    two = problem(sign_in(client, username="nobody"), 401, "invalid-credentials")
    assert one["detail"] == two["detail"]


@pytest.mark.parametrize("passwd", ["", None, "5f4dcc3b5aa765d61d8327deb882cf99", "$P$B1234567890123456789012345678901"])
def test_other_hash_formats_are_refused(client, passwd):
    f.staff("agent", f.dept(), passwd=passwd)
    problem(sign_in(client, password="password"), 401, "invalid-credentials")


def test_a_locked_agent_cannot_sign_in(client):
    f.staff("agent", f.dept(), isactive=False)
    problem(sign_in(client), 401, "invalid-credentials")


def test_repeated_failures_are_refused_with_429_even_for_the_right_password(client):
    f.staff("agent", f.dept())
    Config.objects.create(namespace="core", key="staff_max_logins", value="3", updated=f.NOW)
    for _ in range(4):
        problem(sign_in(client, password="nope"), 401, "invalid-credentials")
    problem(sign_in(client), 429, "too-many-attempts")
    # another agent from the same address is not locked out
    f.staff("other", f.dept("Other"))
    assert sign_in(client, "other").status_code == 201


def test_a_good_sign_in_clears_the_strikes(client):
    f.staff("agent", f.dept())
    Config.objects.create(namespace="core", key="staff_max_logins", value="3", updated=f.NOW)
    for _ in range(3):
        sign_in(client, password="nope")
    assert sign_in(client).status_code == 201
    for _ in range(3):
        sign_in(client, password="nope")
    assert sign_in(client).status_code == 201


@pytest.mark.parametrize("change", ["two_factor", "ldap", "change_passwd"])
def test_accounts_the_new_backend_cannot_handle_yet_are_told_so(client, change):
    s = f.staff("agent", f.dept(), backend="ldap" if change == "ldap" else None, change_passwd=change == "change_passwd")
    if change == "two_factor":
        Config.objects.create(namespace=f"staff.{s.pk}", key="default_2fa", value="otp:email", updated=f.NOW)
    body = problem(sign_in(client), 403, "sign-in-not-supported")
    assert "classic panel" in body["detail"]
    problem(client.get("/api/v1/me"), 401, "not-signed-in")


def test_missing_fields_are_422_with_the_errors(client):
    body = problem(with_csrf(client).post(URL, {"username": ""}, format="json"), 422, "validation")
    assert set(body["errors"]) == {"username", "password"}


def test_changing_the_password_ends_the_session(client):
    s = f.staff("agent", f.dept())
    sign_in(client)
    assert client.get("/api/v1/me").status_code == 200
    s.passwd = f.php_hash("something else entirely")
    s.save()
    problem(client.get("/api/v1/me"), 401, "not-signed-in")


def test_locking_the_account_ends_the_session(client):
    s = f.staff("agent", f.dept())
    sign_in(client)
    s.isactive = False
    s.save()
    problem(client.get("/api/v1/me"), 401, "not-signed-in")


@override_settings(SESSION_ABSOLUTE_SECONDS=0)
def test_a_session_has_a_maximum_age(client):
    f.staff("agent", f.dept())
    sign_in(client)
    problem(client.get("/api/v1/me"), 401, "not-signed-in")


def test_unsafe_requests_while_signed_in_need_the_csrf_header(client):
    f.staff("agent", f.dept())
    sign_in(client)
    client.credentials()  # drop the header, keep the cookies
    problem(client.delete("/api/v1/auth/sessions/current"), 403, "forbidden")


def test_unknown_addresses_answer_with_a_problem(client):
    problem(client.get("/api/v1/nothing-here"), 404, "not-found")


class Req:
    def __init__(self, **meta):
        self.META = meta


def test_client_ip_ignores_what_the_client_wrote_in_forwarded_for():
    req = Req(REMOTE_ADDR="172.18.0.5", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9")
    assert client_ip(req) == "172.18.0.5"  # no proxy configured: only the socket counts
    with override_settings(BEHIND_PROXY=True, PROXY_HOPS=1):
        assert client_ip(req) == "203.0.113.9"  # the proxy's own entry, not the spoofed 6.6.6.6
    with override_settings(BEHIND_PROXY=True, PROXY_HOPS=2):
        assert client_ip(req) == "6.6.6.6"
    with override_settings(BEHIND_PROXY=True, PROXY_HOPS=3):
        assert client_ip(req) == "172.18.0.5"  # fewer entries than proxies: do not guess
