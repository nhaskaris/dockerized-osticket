import hashlib
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from api import filters, stock_templates
from api.mail import notices
from osticket.models import (
    ApiKey,
    Attachment,
    Config,
    Content,
    Department,
    EmailAccount,
    EmailTemplate,
    File,
    Filter,
    FilterAction,
    FilterRule,
    Form,
    HelpTopicForm,
    Sla,
    Ticket,
    Webhook,
)
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    support = f.dept("Support")
    boss = f.staff("boss", support, isadmin=True)
    return dict(support=support, c=login(boss), bob=f.staff("bob", support))


def post(w, path, data):
    return w["c"].post(f"/api/v1/{path}", data, format="json")


def patch(w, path, data):
    return w["c"].patch(f"/api/v1/{path}", data, format="json")


def add(w, path, data):
    r = post(w, path, data)
    assert r.status_code == 201, r.content
    return r.json()


@pytest.mark.parametrize("name", ["sla-plans", "ban-rules", "api-keys", "pages", "template-sets", "webhooks", "help-topics", "ticket-filters", "emails", "lists", "schedules", "forms"])
def test_managed_lists_are_for_administrators(w, name):
    bob = login(w["bob"])
    for path in (name, f"{name}/form"):
        assert bob.get(f"/api/v1/{path}").status_code == 403
        assert w["c"].get(f"/api/v1/{path}").status_code == 200
    assert bob.post(f"/api/v1/{name}/bulk", {"ids": [1], "action": "delete"}, format="json").status_code == 403


def test_sla_plans_and_what_uses_them(w):
    keep = add(w, "sla-plans", {"name": "Default", "grace_period": 24})["values"]["id"]
    pk = add(w, "sla-plans", {"name": "Fast", "grace_period": 1, "transient": True})["values"]["id"]
    Config.objects.create(namespace="core", key="default_sla_id", value=str(keep), updated=f.NOW)
    assert post(w, "sla-plans", {"name": "fast", "grace_period": 1}).status_code == 422
    assert post(w, "sla-plans", {"name": "x"}).status_code == 422
    assert patch(w, f"sla-plans/{pk}", {"grace_period": 9000}).status_code == 422
    assert patch(w, f"sla-plans/{pk}", {"is_active": False}).json()["values"]["transient"] is True
    assert Sla.objects.get(pk=pk).flags == 0x8
    ticket = f.ticket("t", w["support"])
    Ticket.objects.filter(pk=ticket.pk).update(sla_id=pk)
    Department.objects.update(sla=pk)
    r = post(w, "sla-plans/bulk", {"ids": [pk, keep], "action": "delete"}).json()
    assert r["done"] == [pk] and r["failed"][0]["id"] == keep
    ticket.refresh_from_db()
    assert ticket.sla_id == keep and not Department.objects.get().sla_id


def test_banned_addresses(w):
    pk = add(w, "ban-rules", {"email": "spam@example.com"})["values"]["id"]
    assert post(w, "ban-rules", {"email": "SPAM@example.com"}).status_code == 422
    assert post(w, "ban-rules", {"email": "nonsense"}).status_code == 422
    assert post(w, "ban-rules/bulk", {"ids": [pk], "action": "disable"}).json()["done"] == [pk]
    assert w["c"].get("/api/v1/ban-rules").json()["results"][0]["is_active"] is False
    assert post(w, "ban-rules/bulk", {"ids": [pk], "action": "delete"}).json()["done"] == [pk]
    assert not FilterRule.objects.exists()


def test_api_keys_show_their_secret_once(w):
    assert post(w, "api-keys", {"ip_address": "nowhere"}).status_code == 422
    made = add(w, "api-keys", {"ip_address": "10.0.0.1", "expires": "2027-01-31", "extra_ips": "10.0.1.0/24"})
    pk, secret = made["values"]["id"], made["secret"]
    key = ApiKey.objects.get()
    assert key.apikey == "sha256:" + hashlib.sha256(secret.encode()).hexdigest() and key.key_prefix == secret[:8]
    r = w["c"].get(f"/api/v1/api-keys/{pk}").json()
    assert "secret" not in r and r["values"]["expires"] == "2027-01-31" and r["values"]["scopes"] == ["read"]
    assert patch(w, f"api-keys/{pk}", {"ip_address": "10.0.0.2"}).status_code == 422
    assert patch(w, f"api-keys/{pk}", {"extra_ips": "10.0.0.0/99"}).status_code == 422
    new = post(w, f"api-keys/{pk}/rotate", {"grace": "1h"}).json()
    old = key.apikey
    key.refresh_from_db()
    assert new["secret"] != secret and key.old_key == old and key.old_until
    assert post(w, f"api-keys/{pk}/rotate", {}).status_code == 200
    key.refresh_from_db()
    assert key.old_key is None


def test_pages_in_use_stay(w):
    pk = add(w, "pages", {"name": "Welcome", "type": "landing", "body": "<p>Hi</p><script>x()</script>"})["values"]["id"]
    assert "script" not in Content.objects.get().body
    assert post(w, "pages", {"name": "welcome", "body": "x"}).status_code == 422
    assert post(w, "pages", {"name": "Empty", "body": "<p></p>"}).status_code == 422
    Config.objects.create(namespace="core", key="landing_page_id", value=str(pk), updated=f.NOW)
    assert patch(w, f"pages/{pk}", {"is_active": False}).status_code == 422
    for action in ("disable", "delete"):
        assert post(w, "pages/bulk", {"ids": [pk], "action": action}).json()["failed"][0]["id"] == pk
    assert w["c"].get("/api/v1/pages").json()["results"][0]["in_use"] is True


def test_template_sets_are_cloned_and_stay_while_used(w):
    first = add(w, "template-sets", {"name": "Main", "is_active": True})["values"]["id"]
    Config.objects.create(namespace="core", key="default_template_id", value=str(first), updated=f.NOW)
    url = f"/api/v1/template-sets/{first}/templates/ticket.reply"
    assert w["c"].get(url).json()["saved"] is False
    body = '<p>Hi %{recipient.name.first}, <a href="%{recipient.ticket_link}">see</a></p><script>x()</script>'
    r = w["c"].put(url, {"subject": "Re: %{ticket.subject}", "body": body}, format="json")
    assert r.status_code == 200, r.content
    assert "%{recipient.ticket_link}" in r.json()["values"]["body"] and "script" not in r.json()["values"]["body"]
    assert w["c"].put(f"/api/v1/template-sets/{first}/templates/nope", {}, format="json").status_code == 404
    copy = add(w, "template-sets", {"name": "Copy", "clone_from": first})["values"]["id"]
    assert EmailTemplate.objects.filter(tpl_id=copy, code_name="ticket.reply").count() == 1
    r = post(w, "template-sets/bulk", {"ids": [first, copy], "action": "delete"}).json()
    assert r["done"] == [copy] and r["failed"][0]["id"] == first
    assert EmailTemplate.objects.count() == 1
    assert patch(w, f"template-sets/{first}", {"is_active": False}).status_code == 422


def test_webhooks(w):
    assert post(w, "webhooks", {"name": "x", "url": "file:///etc/passwd"}).status_code == 422
    made = add(w, "webhooks", {"name": "Chat", "url": "https://example.com/h", "events": ["ticket.created"]})
    pk = made["values"]["id"]
    assert Webhook.objects.get().event_new_ticket == 1 and made["values"]["events"] == ["ticket.created"]
    assert patch(w, f"webhooks/{pk}", {"events": ["nothing"]}).status_code == 422
    assert post(w, "webhooks/bulk", {"ids": [pk], "action": "delete"}).json()["done"] == [pk]
    assert not Webhook.objects.exists()


def test_help_topics_keep_one_active_and_their_tickets(w):
    ticket_form = Form.objects.create(type="T", flags=0, title="Ticket", name="", created=f.NOW, updated=f.NOW)
    first = add(w, "help-topics", {"name": "General Inquiry"})["values"]
    assert first["forms"] == [{"id": ticket_form.pk, "disabled_fields": []}]
    pk = add(w, "help-topics", {"name": "Printers", "parent_id": first["id"], "forms": []})["values"]["id"]
    assert HelpTopicForm.objects.filter(topic_id=pk).count() == 0
    assert post(w, "help-topics", {"name": "Net"}).status_code == 422
    assert post(w, "help-topics", {"name": "general inquiry"}).status_code == 422
    assert patch(w, f"help-topics/{first['id']}", {"parent_id": pk}).status_code == 422
    assert patch(w, f"help-topics/{pk}", {"custom_numbers": True, "number_format": "x"}).status_code == 422
    assert post(w, "help-topics/bulk", {"ids": [pk], "action": "archive"}).json()["done"] == [pk]
    assert patch(w, f"help-topics/{first['id']}", {"status": "disabled"}).status_code == 422
    assert post(w, "help-topics/bulk", {"ids": [first["id"]], "action": "delete"}).json()["failed"]
    ticket = f.ticket("t", w["support"])
    Ticket.objects.filter(pk=ticket.pk).update(topic_id=pk)
    assert post(w, "help-topics/bulk", {"ids": [pk], "action": "delete"}).json()["done"] == [pk]
    ticket.refresh_from_db()
    assert not ticket.topic_id
    assert post(w, "sla-plans/bulk", {"ids": [1], "action": "archive"}).status_code == 422


def test_ticket_filters_replace_rules_and_actions(w):
    Department.objects.update(flags=4)
    rule = {"field": "email", "how": "contains", "value": "@example.com"}
    base = {"name": "VIP", "order": 1, "target": "Web", "is_active": True}
    assert post(w, "ticket-filters", base).status_code == 422
    assert post(w, "ticket-filters", base | {"rules": [rule | {"how": "match", "value": "("}]}).status_code == 422
    assert post(w, "ticket-filters", base | {"rules": [rule], "actions": [{"type": "dept", "settings": {"dept_id": 999}}]}).status_code == 422
    made = add(w, "ticket-filters", base | {"rules": [rule], "actions": [{"type": "noresp"}]})["values"]
    assert FilterAction.objects.get().configuration == "[]"
    pk = made["id"]
    r = patch(w, f"ticket-filters/{pk}", {"rules": [rule | {"how": "match", "value": "vip"}],
                                          "actions": [{"type": "dept", "settings": {"dept_id": w["support"].pk}}]})
    assert r.status_code == 200, r.content
    assert FilterRule.objects.get().val == "/vip/iu" and FilterAction.objects.get().type == "dept"
    assert filters.evaluate({"email": "vip@example.com"}, "vip@example.com").values["department"] == w["support"].pk
    assert patch(w, f"ticket-filters/{pk}", {"order": 2}).status_code == 200
    assert FilterAction.objects.count() == 1
    assert post(w, "ticket-filters/bulk", {"ids": [pk], "action": "delete"}).json()["done"] == [pk]
    assert not Filter.objects.exclude(name="SYSTEM BAN LIST").exists() and not FilterAction.objects.filter(filter_id=pk).exists()


def test_system_addresses_and_their_mailboxes(w):
    main = add(w, "emails", {"email": "help@example.org", "name": "Help"})["values"]["id"]
    Config.objects.create(namespace="core", key="default_email_id", value=str(main), updated=f.NOW)
    assert post(w, "emails", {"email": "HELP@example.org", "name": "x"}).status_code == 422
    assert post(w, "emails", {"email": w["bob"].email, "name": "x"}).status_code == 422
    pk = add(w, "emails", {"email": "it@example.org", "name": "IT"})["values"]["id"]
    assert "mailbox.host" in patch(w, f"emails/{pk}", {"mailbox": {"active": True}}).json()["errors"]
    assert "mailbox.auth" in patch(w, f"emails/{pk}", {"mailbox": {"auth": "basic"}}).json()["errors"]
    r = patch(w, f"emails/{pk}", {"mailbox": {"host": "imap.example.org", "port": 993, "protocol": "IMAP"},
                                  "smtp": {"active": True, "host": "smtp.example.org", "port": 587, "auth": "none"}})
    assert r.status_code == 200, r.content
    assert r.json()["values"]["mailbox"]["host"] == "imap.example.org" and r.json()["values"]["smtp"]["active"]
    Department.objects.update(email=pk, autoresp_email=pk)
    r = post(w, "emails/bulk", {"ids": [main, pk], "action": "delete"}).json()
    assert r["done"] == [pk] and r["failed"][0]["id"] == main
    d = Department.objects.get()
    assert d.email_id == main and not d.autoresp_email_id and not EmailAccount.objects.exists()
    assert post(w, "emails/bulk", {"ids": [main], "action": "disable"}).status_code == 422


def test_unsaved_messages_show_and_send_the_stock_text(w, settings, tmp_path):
    pk = add(w, "template-sets", {"name": "Fresh"})["values"]["id"]
    r = w["c"].get(f"/api/v1/template-sets/{pk}/templates/ticket.overdue").json()
    assert not r["saved"] and r["values"]["subject"] == "Stale Ticket Alert" and "%{ticket.number}" in r["values"]["body"]
    Department.objects.update(tpl=pk)
    found = notices.template_for(Department.objects.get(), "task.overdue.alert")
    assert found.subject == "Stale Task Alert" and found.pk is None
    settings.OST_LANGUAGES_DIR = str(Path(__file__).resolve().parents[2] / "languages")
    assert stock_templates.stock("el", "ticket.overdue")[0] != "Stale Ticket Alert"


def test_pictures_in_a_page_are_kept_and_shown(w, settings):
    png = SimpleUploadedFile("dot.png", b"\\x89PNG\\r\\n\\x1a\\n" + b"0" * 20, content_type="image/png")
    token = w["c"].post("/api/v1/uploads", {"file": png}).json()["results"][0]
    key = File.objects.get().key
    out = add(w, "pages", {"name": "Pic", "body": f'<p>Logo <img src="cid:{key}"></p>', "new_files": [token["token"]]})
    pk, picture = out["values"]["id"], Attachment.objects.get(type="P")
    url = f"/api/v1/pages/{pk}/attachments/{picture.pk}"
    assert picture.inline and url in out["values"]["body"] and w["c"].get(url).status_code == 200
    patch(w, f"pages/{out['values']['id']}", {"body": out["values"]["body"]})
    assert f"cid:{key}" in Content.objects.get(name="Pic").body and Attachment.objects.filter(type="P").count() == 1


def test_sending_a_test_mail_and_checking_a_mailbox(w, settings, monkeypatch):
    pk = add(w, "emails", {"email": "it@example.org", "name": "IT"})["values"]["id"]
    assert post(w, f"emails/{pk}/test", {"to": "me@example.org"}).status_code == 422
    assert post(w, f"emails/{pk}/mailbox-check", {}).json()["detail"].startswith("No mailbox")
    patch(w, f"emails/{pk}", {"smtp": {"active": True, "host": "smtp.example.org", "port": 25, "auth": "none"},
                              "mailbox": {"host": "imap.example.org", "port": 993, "protocol": "IMAP"}})
    sent = []
    monkeypatch.setattr("api.mail.smtp.deliver", lambda account, message, to, sender: sent.append(to))
    assert post(w, f"emails/{pk}/test", {"to": "me@example.org"}).json() == {"sent": True, "host": "smtp.example.org"}
    assert sent == [["me@example.org"]]
    assert "sign-in" in post(w, f"emails/{pk}/mailbox-check", {}).json()["detail"]
    settings.OST_MAIL_ENABLED = False
    assert post(w, f"emails/{pk}/test", {"to": "me@example.org"}).status_code == 409
