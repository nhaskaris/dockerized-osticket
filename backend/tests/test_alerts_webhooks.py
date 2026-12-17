import json

import pytest

from api import webhooks
from osticket.models import (
    Config,
    EmailTemplate,
    EmailTemplateGroup,
    Role,
    Staff,
    Webhook,
    WebhookDelivery,
)
from tests import factories as f
from tests.test_mail import client, mailworld  # noqa: F401

pytestmark = pytest.mark.django_db

ROLE = {"ticket.reply": 1, "ticket.transfer": 1, "ticket.assign": 1, "ticket.close": 1, "ticket.create": 1}


def setting(**values):
    for key, value in values.items():
        Config.objects.update_or_create(namespace="core", key=key, defaults={"value": value, "updated": f.NOW})


def templates(**codes):
    group = EmailTemplateGroup.objects.first()
    for code, (subject, body) in codes.items():
        EmailTemplate.objects.create(tpl=group, code_name=code.replace("_", "."), subject=subject, body=body, created=f.NOW, updated=f.NOW)


@pytest.fixture
def world(mailworld):  # noqa: F811
    w = mailworld
    Role.objects.filter(pk=w["ann"].role_id).update(permissions=json.dumps(ROLE))
    w["bob"] = f.staff("bob", w["support"], role=w["ann"].role, firstname="Bob", lastname="Agent")
    w["sales"] = f.dept("Sales")
    w["dora"] = f.staff("dora", w["sales"], role=w["ann"].role, firstname="Dora", lastname="Sales")
    Staff.objects.update(onvacation=False)
    return w


def subjects(w):
    return sorted((m["To"], m["Subject"]) for m, _, _ in w["sent"])


def test_transfer_alert_goes_to_the_new_departments_members(world):
    w = world
    templates(transfer_alert=("Ticket #%{ticket.number} transfer - %{ticket.dept.name}", "Hi %{recipient.name}, by %{staff.name.short}: %{comments}"))
    setting(transfer_alert_active="1", transfer_alert_dept_members="1")
    r = client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/transfer", {"department": w["sales"].pk, "comments": "<p>yours</p>"}, format="json")
    assert r.status_code in (200, 204), r.content
    assert [t for t, _ in subjects(w)] == [f"Dora Sales <{w['dora'].email}>"]
    text = w["sent"][0][0].get_body(("plain",)).get_content()
    assert "Hi Dora Sales" in text and "yours" in text
    assert w["sent"][0][0]["Subject"].endswith("Sales")


def test_no_alert_when_the_setting_is_off(world):
    w = world
    templates(transfer_alert=("s", "b"))
    client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/transfer", {"department": w["sales"].pk}, format="json")
    assert w["sent"] == []


def test_assignment_alert_goes_to_the_assignee_but_not_for_a_claim(world):
    w = world
    templates(assigned_alert=("Ticket Assigned to you", "Hi %{assignee.name.first}, by %{assigner.name.short}: %{comments}"))
    setting(assigned_alert_active="1", assigned_alert_staff="1")
    c = client(w["ann"])
    r = c.patch(f"/api/v1/tickets/{w['t'].pk}", {"assignee": {"staff": w["bob"].pk}, "comments": "<p>please</p>"}, format="json")
    assert r.status_code == 200, r.content
    assert [t for t, _ in subjects(w)] == [f"Bob Agent <{w['bob'].email}>"]
    assert "Hi Bob" in w["sent"][0][0].get_body(("plain",)).get_content()
    w["sent"].clear()
    c.patch(f"/api/v1/tickets/{w['t'].pk}", {"assignee": {"staff": w["ann"].pk}}, format="json")
    assert w["sent"] == []


def test_note_alert_reaches_the_assignee_and_not_the_poster(world):
    w = world
    templates(note_alert=("Activity #%{ticket.number}", "%{activity}: %{note.title} %{note.message}"))
    setting(note_alert_active="1", note_alert_assigned="1")
    w["t"].staff = w["bob"]
    w["t"].save()
    c = client(w["ann"])
    c.post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "note", "title": "Heads up", "body": "check the toner"}, format="json")
    assert [t for t, _ in subjects(w)] == [f"Bob Agent <{w['bob'].email}>"]
    assert "New Internal Note" in w["sent"][0][0].get_body(("plain",)).get_content()
    w["sent"].clear()
    client(w["bob"]).post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "note", "body": "my own note"}, format="json")
    assert w["sent"] == []


def test_new_ticket_alert_goes_to_the_departments_members(world):
    w = world
    templates(ticket_alert=("New Ticket Alert", "New ticket #%{ticket.number}: %{message}"))
    setting(ticket_alert_active="1", ticket_alert_dept_members="1", default_dept_id=str(w["sales"].pk))
    from tests.test_api_ticket_more import topic_setup
    topic = topic_setup({"support": w["sales"], "open": f.status("Open", "open")})
    r = client(w["ann"]).post("/api/v1/tickets", {"user": w["t"].user_id, "topic": topic.pk, "subject": "Toner", "text": "empty",
                                                   "department": w["sales"].pk}, format="json")
    assert r.status_code == 201, r.content
    assert [t for t, _ in subjects(w)] == [f"Dora Sales <{w['dora'].email}>"]
    assert "empty" in w["sent"][0][0].get_body(("plain",)).get_content()


@pytest.fixture
def hook(world):
    calls = []
    Webhook.objects.create(status=1, name="h", url="http://hook.test/in", method="POST", headers="X-Key: abc", timeout=5, topic_ids="",
                           max_retries=3, event_new_ticket=1, event_ticket_closed=1, event_staff_reply=1, event_client_reply=0,
                           event_staff_note=1, created=f.NOW, updated=f.NOW)
    outcome = {"ok": True}

    def fake(config, payload, attempt):
        calls.append((payload["event"], attempt, dict(payload)))
        return {"ok": outcome["ok"], "code": 200 if outcome["ok"] else 500, "error": "" if outcome["ok"] else "HTTP 500"}

    import api.webhooks as module
    module.fire = fake
    yield calls, outcome
    import importlib
    importlib.reload(module)


def test_webhooks_for_notes_and_replies_and_close_after_reply(hook, world):
    calls, _ = hook
    w = world
    c = client(w["ann"])
    c.post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "note", "title": "T", "body": "a note"}, format="json")
    closed = f.status("Closed", "closed")
    c.post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "response", "body": "All done now", "status": closed.pk, "reply_to": "none"},
           format="json")
    assert [e for e, _, _ in calls] == ["staff.note", "staff.reply", "ticket.closed"]
    note = calls[0][2]
    assert note["message"] == "a note" and note["poster_type"] == "Staff" and note["number"] == w["t"].number and note["delivery_id"]


def test_webhook_topic_filter_and_failed_delivery_retries(hook, world):
    calls, outcome = hook
    w = world
    Webhook.objects.update(topic_ids="999")
    client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "note", "body": "x"}, format="json")
    assert calls == []
    Webhook.objects.update(topic_ids="")
    outcome["ok"] = False
    client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "note", "body": "y"}, format="json")
    row = WebhookDelivery.objects.get()
    assert row.status == "pending" and row.attempts == 1 and row.last_error == "HTTP 500" and json.loads(row.payload)["message"] == "y"
    WebhookDelivery.objects.update(next_attempt=f.NOW)
    outcome["ok"] = True
    assert webhooks.process_retries() == 1
    row.refresh_from_db()
    assert row.status == "success" and row.attempts == 2 and calls[-1][1] == 2


def test_webhook_gives_up_after_the_last_retry(hook, world):
    calls, outcome = hook
    outcome["ok"] = False
    Webhook.objects.update(max_retries=1)
    client(world["ann"]).post(f"/api/v1/tickets/{world['t'].pk}/entries", {"type": "note", "body": "z"}, format="json")
    WebhookDelivery.objects.update(next_attempt=f.NOW)
    webhooks.process_retries()
    assert WebhookDelivery.objects.get().status == "failed"


def test_only_http_urls_are_called():
    hooked = Webhook(url="file:///etc/passwd", headers="", timeout=1)
    assert webhooks.fire(hooked, {"event": "x", "delivery_id": "1"}, 1)["ok"] is False
