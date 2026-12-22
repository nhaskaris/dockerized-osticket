import pytest
from rest_framework.test import APIClient

from api.mail.messageid import access_token
from api.passwords import hash_new
from osticket.models import Config, Ticket, User, UserAccount, UserEmail
from tests import factories as f

pytestmark = pytest.mark.django_db
PASSWORD = "Correct-Horse-9-Battery"
NEW = "Another-Long-Secret-42"


def config(**values):
    for key, value in values.items():
        Config.objects.update_or_create(namespace="core", key=key, defaults={"value": value, "updated": f.NOW})


def person(email, status=1, password=PASSWORD):
    user = User.objects.create(default_email=None, org=None, status=0, name="Pat Doe", created=f.NOW, updated=f.NOW)
    user.default_email = UserEmail.objects.create(user=user, flags=0, address=email)
    user.save()
    account = None
    if status is not None:
        account = UserAccount.objects.create(user=user, status=status, registered=f.NOW,
                                             passwd=hash_new(password) if password else None)
    return user, account


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr("api.mail.system.send_to_user", lambda user, kind, extra: sent.append((user, kind, extra)) or True)
    monkeypatch.setattr("api.portal_account.time.sleep", lambda s: None)
    return sent


def signed_in(client):
    return client.get("/api/v1/portal/session").json()["user"]


def test_account_sign_in_and_out(mails):
    config(client_max_logins="2")
    user, account = person("pat@example.com")
    c = APIClient()
    url = "/api/v1/portal/sessions"
    assert c.post(url, {"username": "pat@example.com", "password": "nope"}, format="json").status_code == 401
    ok = c.post(url, {"username": "pat@example.com", "password": PASSWORD}, format="json")
    assert ok.status_code == 200 and ok.json()["user"]["id"] == user.pk and not signed_in(c)["guest"]
    assert c.delete(url).status_code == 204 and signed_in(c) is None
    c.post(url, {"username": "pat@example.com", "password": PASSWORD}, format="json")
    UserAccount.objects.filter(pk=account.pk).update(status=1 | 2)
    assert signed_in(c) is None
    assert c.post(url, {"username": "pat@example.com", "password": PASSWORD}, format="json").status_code == 403
    for _ in range(4):
        last = c.post(url, {"username": "pat@example.com", "password": "nope"}, format="json")
    assert last.status_code == 429


def test_sign_in_needs_csrf(mails):
    person("pat@example.com")
    c = APIClient(enforce_csrf_checks=True)
    body = {"username": "pat@example.com", "password": PASSWORD}
    assert c.post("/api/v1/portal/sessions", body, format="json").status_code == 403


def test_guest_gets_a_link_and_it_signs_in(mails):
    config(allow_auth_tokens="1", client_verify_email="1")
    owner, _ = person("owner@example.com", status=None)
    ticket = f.ticket()
    Ticket.objects.filter(pk=ticket.pk).update(user=owner)
    ticket = Ticket.objects.select_related("user", "user__default_email").get(pk=ticket.pk)
    address = ticket.user.default_email.address
    c = APIClient()
    url = "/api/v1/portal/sessions"
    assert c.post(url, {"email": "who@example.com", "number": ticket.number}, format="json").status_code == 401
    out = c.post(url, {"email": address, "number": ticket.number}, format="json")
    assert out.json()["status"] == "link" and signed_in(c) is None
    link = mails[-1][2]["recipient"]["ticket_link"]
    token = link.split("auth=")[1]
    assert c.post(url, {"token": token[:-1] + ("0" if token[-1] != "0" else "1")}, format="json").status_code == 401
    assert c.post(url, {"token": token}, format="json").json()["ticket_id"] == ticket.pk
    assert signed_in(c)["guest"] is True
    old = access_token(owner=True, user_id=ticket.user_id, ticket_id=ticket.pk, issued_at=1000,
                       ticket_created=ticket.created.strftime("%Y-%m-%d %H:%M:%S"))
    assert c.post(url, {"token": old}, format="json").status_code == 401


def test_register_then_activate(mails):
    config(client_registration="public")
    existing, _ = person("old@example.com", status=None)
    c = APIClient()
    assert "fields" in c.get("/api/v1/portal/accounts").json()
    out = c.post("/api/v1/portal/accounts", {"name": "Someone Else", "email": "old@example.com"}, format="json")
    assert out.status_code == 201
    existing.refresh_from_db()
    assert existing.name == "Pat Doe" and UserAccount.objects.get(user=existing).status == 0
    token = mails[-1][2]["token"]
    url = f"/api/v1/portal/password-resets/{token}"
    assert c.get(url).json() == {"activation": True, "needs_password": True}
    assert c.put(url, {"new_password": "short"}, format="json").status_code == 422
    assert c.put(url, {"new_password": NEW}, format="json").json()["activated"] is True
    assert signed_in(c)["id"] == existing.pk and c.get(url).status_code == 404
    config(client_registration="disabled")
    assert c.post("/api/v1/portal/accounts", {"name": "N", "email": "n@example.com"}, format="json").status_code == 404


def test_password_reset(mails):
    user, _ = person("pat@example.com")
    other, _ = person("other@example.com")
    c = APIClient()
    assert c.post("/api/v1/portal/password-resets", {"username": "ghost@example.com"}, format="json").status_code == 204
    assert mails == []
    assert c.post("/api/v1/portal/password-resets", {"username": "pat@example.com"}, format="json").status_code == 204
    url = f"/api/v1/portal/password-resets/{mails[-1][2]['token']}"
    assert c.put(url, {"username": "other@example.com", "new_password": NEW}, format="json").status_code == 422
    assert c.put(url, {"username": "pat@example.com", "new_password": NEW}, format="json").status_code == 200
    assert signed_in(c)["id"] == user.pk
    fresh = APIClient()
    assert fresh.post("/api/v1/portal/sessions", {"username": "pat@example.com", "password": NEW}, format="json").status_code == 200
