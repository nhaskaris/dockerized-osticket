import base64
import hashlib
import hmac
import json
import re
import struct

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from api.mail import messageid, smtp
from api.mail.render import NameValue, Raw, render
from api.mail.secrets import decrypt
from api.mail.text import html_to_text
from osticket.models import (
    Config,
    Email,
    EmailAccount,
    EmailTemplate,
    EmailTemplateGroup,
    Role,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
)
from tests import factories as f

pytestmark = pytest.mark.django_db

# produced by osTicket's own Crypto::encrypt('hunter2 / pässword', 'test-salt-123', md5('smtpuseremail.1.account.2'))
PHP_CIPHER = "$2$JDEkr0gNuzREt/HC8aD4YC29IU6j8z6Ty9amJMzEPUIDdn0dOJiY3zVGk6GjLktQ4Xum"


def test_a_password_encrypted_by_osticket_is_read_back():
    sub = hashlib.md5(b"smtpuseremail.1.account.2").hexdigest()  # noqa: S324
    assert decrypt(PHP_CIPHER, sub, salt="test-salt-123") == "hunter2 / pässword"
    assert decrypt(PHP_CIPHER, sub, salt="another salt") is None
    assert decrypt("garbage", sub, salt="x") is None and decrypt("", sub, salt="x") is None


def test_message_id_carries_a_mac_osticket_can_check():
    mid = messageid.message_id("support@example.com", utype="M", user_id=0, entry_id=7, thread_id=3, salt="s", rand="abcde")
    head, domain = mid.split("@")
    assert domain == "example.com" and re.fullmatch(r"C.{6}-abcde-[A-Za-z0-9+/]+", head)
    raw = base64.b64decode(head.split("-", 2)[2] + "==")
    assert struct.unpack("<IIIc", raw[:13]) == (0, 7, 3, b"M")
    assert raw[13:] == hmac.new(b"s", b"C" + raw[:13] + b"abcde" + messageid.system_code("s").encode(), hashlib.sha256).digest()[:16]


def test_base32_and_the_access_token_shape():
    assert messageid.base32(struct.pack("<II", 9, 14)) == "beaaaaaoaaaaa"  # what osTicket prints for user 9, ticket 14
    token = messageid.access_token(owner=True, user_id=9, ticket_id=14, ticket_created="2026-12-12 13:59:09", salt="s", issued_at=1800000000)
    assert re.fullmatch(r"o2x[a-z0-5]{13}[0-9a-f]{8}[0-9a-f]{64}", token)


def test_template_variables():
    scope = {"ticket": {"number": "1<2", "name": NameValue("Karen Customer")}, "response": Raw("<b>hi</b>"), "secret": {"passwd": "x"}}
    out = render("%{ticket.number} %{ticket.name.first} %{ticket.name} %{response} %{nothing.here} %%7Bticket.number%7D", scope)
    assert out == "1&lt;2 Karen Karen Customer <b>hi</b>  1&lt;2"
    assert render("%{ticket.number}", scope, is_html=False) == "1<2"
    assert render("%{secret.passwd}", scope) == ""


def test_html_to_text_keeps_links_and_lines():
    text = html_to_text('<h3>Dear Karen,</h3><div>Line one<br>two</div><a href="https://x.example/v">view</a><style>p{}</style>')
    assert "Dear Karen," in text and "Line one\ntwo" in text and "view <https://x.example/v>" in text and "p{}" not in text


def test_connection_security_follows_the_port_or_the_prefix():
    assert smtp.connection("mail.example.com", 465) == ("mail.example.com", "ssl")
    assert smtp.connection("mail.example.com", 587) == ("mail.example.com", "tls")
    assert smtp.connection("mail.example.com", 25) == ("mail.example.com", None)
    assert smtp.connection("tls://mail.example.com", 2525) == ("mail.example.com", "tls")
    assert smtp.connection("plain://mail.example.com", 587) == ("mail.example.com", None)


# ---------------------------------------------------------------------------------------------- a reply goes out


def role(perms):
    return Role.objects.create(flags=1, name="r", permissions=json.dumps(perms), created=f.NOW, updated=f.NOW)


@pytest.fixture
def mailworld(settings, monkeypatch):
    settings.OST_SECRET_SALT = "unit-test-salt"
    from api.mail.secrets import secret_salt
    secret_salt.cache_clear()
    sent = []
    monkeypatch.setattr(smtp, "deliver", lambda account, message, recipients, envelope_from: sent.append((message, recipients, envelope_from)))
    email = Email.objects.create(noautoresp=0, priority=None, dept=None, topic=None, email="support@example.com",
                                 name="Help Desk", created=f.NOW, updated=f.NOW)
    EmailAccount.objects.create(email=email, type="smtp", auth_bk="none", active=1, host="smtp.test", port=25, protocol="SMTP",
                                encryption="NONE", fetchfreq=0, postfetch="", num_errors=0, created=f.NOW, updated=f.NOW)
    group = EmailTemplateGroup.objects.create(isactive=1, name="t", lang="en_US", created=f.NOW, updated=f.NOW)
    EmailTemplate.objects.create(tpl=group, code_name="ticket.reply", subject="Re: %{ticket.subject} [#%{ticket.number}]",
                                 body="Dear %{recipient.name.first}, %{response} -- %{signature} %{recipient.ticket_link}",
                                 created=f.NOW, updated=f.NOW)
    for key, value in (("default_email_id", str(email.pk)), ("default_template_id", str(group.pk)),
                       ("helpdesk_url", "http://help.test/"), ("allow_auth_tokens", "1"), ("min_staff_reply_chars", "1"),
                       ("enable_richtext", "1"), ("strip_quoted_reply", "1"), ("reply_separator", "-- reply above --")):
        Config.objects.create(namespace="core", key=key, value=value, updated=f.NOW)
    support = f.dept("Support")
    ann = f.staff("ann", support, role=role({"ticket.reply": 1}), signature="Ann, Support")
    karen = f.end_user("Karen Customer", "karen@example.org")
    t = f.ticket("Printer is on fire", support, user=karen)
    thread = Thread.objects.create(object_id=t.pk, object_type=Thread.TICKET, created=f.NOW)
    return dict(sent=sent, ann=ann, t=t, thread=thread, support=support)


def client(staff):
    c = APIClient(enforce_csrf_checks=True)
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    c.post("/api/v1/auth/sessions", {"username": staff.username, "password": f.PASSWORD}, format="json")
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    return c


def test_a_reply_is_mailed_to_the_user_with_the_template(mailworld):
    w = mailworld
    r = client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/entries",
                              {"type": "response", "body": "Fixed it", "signature": "mine"}, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["mail"] == {"sent": True}
    message, recipients, envelope_from = w["sent"][0]
    assert recipients == ["karen@example.org"] and envelope_from == "support@example.com"
    assert message["Subject"] == f"Re: Printer is on fire [#{w['t'].number}]"
    assert message["From"] == "Help Desk <support@example.com>" and message["X-Mailer"] == "osTicket Mailer"
    text = message.get_body(("plain",)).get_content()
    assert "Dear Karen" in text and "Fixed it" in text and "Ann, Support" in text and "Ref-Mid: C" in text
    html_part = message.get_body(("html",)).get_content()
    assert 'class="mid-C' in html_part and "-- reply above --" in html_part and "view.php?auth=o2x" in html_part
    assert message["Message-ID"].startswith("<C") and message["Message-ID"].endswith("@example.com>")


def test_reply_to_none_and_notes_send_nothing(mailworld):
    w = mailworld
    c = client(w["ann"])
    url = f"/api/v1/tickets/{w['t'].pk}/entries"
    assert c.post(url, {"type": "response", "body": "quiet", "reply_to": "none"}, format="json").json()["mail"] == {"sent": None}
    assert c.post(url, {"type": "note", "body": "internal"}, format="json").status_code == 201
    assert w["sent"] == []


def test_collaborators_are_copied_and_the_link_loses_its_token(mailworld):
    w = mailworld
    bob = f.end_user("Bob Copy", "bob@example.org")
    ThreadCollaborator.objects.create(thread=w["thread"], user=bob, flags=1, role="M", created=f.NOW, updated=f.NOW)
    r = client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "response", "body": "Hello all"}, format="json")
    assert r.status_code == 201
    message, recipients, _ = w["sent"][0]
    assert recipients == ["karen@example.org", "bob@example.org"] and "bob@example.org" in message["Cc"]
    assert f"view.php?id={w['t'].pk}" in message.get_body(("html",)).get_content()


def test_a_mail_failure_does_not_undo_the_stored_reply(mailworld, monkeypatch):
    w = mailworld

    def boom(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(smtp, "deliver", boom)
    r = client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "response", "body": "Stored anyway"}, format="json")
    assert r.status_code == 201 and r.json()["mail"] == {"sent": False}
    assert ThreadEntry.objects.filter(type="R", body="Stored anyway").exists()


def _topic(w):
    from osticket.models import Config
    from tests.test_api_ticket_more import topic_setup
    topic = topic_setup({"support": w["support"], "open": f.status("Open", "open")})
    Config.objects.filter(key="default_email_id").update(updated=f.NOW)
    return topic


def _notice(w, active):
    from osticket.models import Config, EmailTemplate, EmailTemplateGroup
    group = EmailTemplateGroup.objects.first()
    EmailTemplate.objects.create(tpl=group, code_name="ticket.notice", subject="[#%{ticket.number}] %{ticket.subject}",
                                 body="Hi %{recipient.name.first}: %{message} / %{response}", created=f.NOW, updated=f.NOW)
    Config.objects.create(namespace="core", key="ticket_notice_active", value=active, updated=f.NOW)
    from osticket.models import Role
    Role.objects.filter(pk=w["ann"].role_id).update(permissions=json.dumps({"ticket.reply": 1, "ticket.create": 1}))


def test_new_ticket_notice_mails_the_message_and_the_first_reply(mailworld):
    w = mailworld
    _notice(w, "1")
    karen = w["t"].user
    r = client(w["ann"]).post("/api/v1/tickets", {"user": karen.pk, "topic": _topic(w).pk, "subject": "Toner", "text": "need toner",
                                                    "response": "On its way", "notify": True}, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["mail"] == {"sent": True}
    message, recipients, _ = w["sent"][0]
    assert recipients == ["karen@example.org"] and message["Subject"].endswith("Toner")
    text = message.get_body(("plain",)).get_content()
    assert "need toner" in text and "On its way" in text and len(w["sent"]) == 1


def test_new_ticket_without_the_notice_setting_mails_only_the_reply(mailworld):
    w = mailworld
    _notice(w, "0")
    karen = w["t"].user
    r = client(w["ann"]).post("/api/v1/tickets", {"user": karen.pk, "topic": _topic(w).pk, "subject": "Toner", "text": "need toner",
                                                    "response": "On its way", "notify": True}, format="json")
    assert r.json()["mail"] == {"sent": True} and w["sent"][0][0]["Subject"].startswith("Re: Toner")
    w["sent"].clear()
    r = client(w["ann"]).post("/api/v1/tickets", {"user": karen.pk, "topic": _topic(w).pk, "subject": "Quiet", "text": "no mail please"},
                              format="json")
    assert r.json()["mail"] == {"sent": None} and w["sent"] == []


def test_a_pasted_picture_is_shown_inline_and_mailed_with_the_reply(mailworld):
    w = mailworld
    c = client(w["ann"])
    upload = c.post("/api/v1/uploads", {"file": SimpleUploadedFile("image1.png", b"\x89PNG picture", "image/png")}, format="multipart")
    token = upload.json()["results"][0]["token"]
    key = token.split(".")[1]
    r = c.post(f"/api/v1/tickets/{w['t'].pk}/entries",
               {"type": "response", "format": "html", "body": f'<p>See <img src="cid:{key}"></p>', "attachments": [token]}, format="json")
    assert r.status_code == 201, r.content
    entry = r.json()["entry"]
    assert entry["attachments"][0]["inline"] and f"/attachments/{entry['attachments'][0]['id']}" in entry["html"]
    message = w["sent"][0][0]
    assert [p["Content-ID"] for p in message.walk() if p.get_content_maintype() == "image"] == [f"<{key}>"]
    assert not list(message.iter_attachments())
