import smtplib

import pytest

from api.mail import smtp
from api.mail.secrets import decrypt, encrypt
from osticket.models import Config, EmailAccount
from tests.test_admin_manage import add, patch, post, w  # noqa: F401, F811
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


@pytest.fixture
def server(monkeypatch, settings):
    """Records sign-ins; refuses the password "wrong"."""
    settings.OST_SECRET_SALT = "test-salt"
    seen = []

    class Box:
        def close(self):
            pass

    def check(kind, loaded):
        seen.append((kind, loaded.host, loaded.username, loaded.password))
        if loaded.password == "wrong":
            raise smtplib.SMTPAuthenticationError(535, b"bad login")

    def imap(account, loaded):
        check("imap", loaded)
        return Box()

    class Session:
        def __init__(self, loaded):
            check("smtp", loaded)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("api.mail.mailbox.open_mailbox", imap)
    monkeypatch.setattr("api.mail.smtp.session", Session)
    return seen


def put(w, pk, data):  # noqa: F811
    return w["c"].put(f"/api/v1/emails/{pk}/authentication", data, format="json")


def test_encrypting_reads_back():
    assert decrypt(encrypt("κωδικός 1!", "sub", salt="s"), "sub", salt="s") == "κωδικός 1!"
    assert encrypt("a", "sub", salt="s") != encrypt("a", "sub", salt="s")


def test_passwords_are_tested_then_kept(w, server):  # noqa: F811
    pk = add(w, "emails", {"email": "it@example.org", "name": "IT"})["values"]["id"]
    mail = {"type": "mailbox", "auth": "basic", "username": "it", "password": "wrong", "host": "imap.example.org",
            "port": 993, "protocol": "IMAP"}
    assert put(w, pk, mail).json()["type"].endswith("sign-in-failed")
    assert not EmailAccount.objects.exists() and not Config.objects.filter(key="passwd").exists()

    r = put(w, pk, mail | {"password": "secret"})
    assert r.status_code == 200, r.content
    assert r.json()["has_password"] and "secret" not in r.content.decode()
    box = EmailAccount.objects.get(type="mailbox")
    assert box.auth_bk == "basic" and smtp.basic_credentials(box) == ("it", "secret")
    assert "secret" not in Config.objects.get(key="passwd").value

    # the stored password is used again, but not sent to another server
    assert put(w, pk, {"type": "mailbox", "auth": "basic", "username": "it2"}).status_code == 200
    assert smtp.basic_credentials(box) == ("it2", "secret")
    other = put(w, pk, {"type": "mailbox", "auth": "basic", "username": "it2", "host": "evil.example.org"})
    assert "password" in other.json()["errors"]

    out = {"type": "smtp", "auth": "mailbox", "host": "smtp.example.org", "port": 587}
    assert put(w, pk, out).status_code == 200
    assert server[-1] == ("smtp", "smtp.example.org", "it2", "secret")
    assert smtp.load(EmailAccount.objects.get(type="smtp")).password == "secret"
    assert put(w, pk, out | {"auth": "none"}).status_code == 200 and server[-1][2] is None
    assert patch(w, f"emails/{pk}", {"mailbox": {"active": True, "fetch_frequency": 5, "fetch_max": 10,
                                                 "after_fetch": "nothing"}}).status_code == 200


def test_who_and_what_may_set_it(w, server):  # noqa: F811
    pk = add(w, "emails", {"email": "it@example.org", "name": "IT"})["values"]["id"]
    out = {"type": "smtp", "auth": "mailbox", "host": "smtp.example.org", "port": 587}
    assert "auth" in put(w, pk, out).json()["errors"]
    assert put(w, pk, out | {"auth": "oauth2:google"}).status_code == 422
    assert "auth" in put(w, pk, out | {"type": "mailbox", "auth": "none"}).json()["errors"]
    assert post(w, f"emails/{pk}/authentication/preview", {"type": "mailbox"}).json()["has_password"] is False
    assert login(w["bob"]).put(f"/api/v1/emails/{pk}/authentication", out, format="json").status_code == 403
