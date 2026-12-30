import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from api.portal_open import CAPTCHA_SESSION, _captcha_digest
from osticket.models import (
    Form,
    FormEntryValue,
    FormField,
    HelpTopic,
    HelpTopicForm,
    ThreadEntry,
    Ticket,
    TicketCdata,
)
from tests import factories as f
from tests.test_portal_account import config, person
from tests.test_portal_tickets import signed

pytestmark = pytest.mark.django_db


@pytest.fixture
def topic():
    dept = f.dept()
    status, priority = f.status(), f.priority()
    config(default_dept_id=str(dept.pk), default_ticket_status_id=str(status.pk), default_priority_id=str(priority.pk))
    Form.objects.create(type="T", title="Details", instructions="", notes="", flags=0, created=f.NOW, updated=f.NOW)
    return HelpTopic.objects.create(topic="General", ispublic=1, flags=2, dept=dept, topic_pid=None, sort=1, noautoresp=0, not_selectable=0, notes="",
                                    created=f.NOW, updated=f.NOW)


def body(topic, **kw):
    return {"topic_id": topic.pk, "subject": "No ink", "text": "The printer is dry", **kw}


def test_a_signed_in_user_opens_a_ticket(topic):
    user, _ = person("a@example.com")
    c = signed("a@example.com")
    assert c.get("/api/v1/portal/tickets/create-options").json()["contact"] == []
    assert c.get(f"/api/v1/portal/help-topics/{topic.pk}/form").status_code == 200
    out = c.post("/api/v1/portal/tickets", body(topic, file=SimpleUploadedFile("a.txt", b"x", "text/plain")), format="multipart")
    assert out.status_code == 201, out.content
    ticket = Ticket.objects.get(pk=out.json()["id"])
    assert ticket.user_id == user.pk and ticket.source == "Web"
    assert TicketCdata.objects.get(ticket=ticket).subject == "No ink"
    assert ThreadEntry.objects.get(thread__object_id=ticket.pk).body == "The printer is dry"


def test_a_guest_needs_the_code_once(topic):
    config(enable_captcha="1", client_max_logins="20")
    c = APIClient()
    data = body(topic, name="Gina Guest", email="gina@example.com")
    assert c.post("/api/v1/portal/tickets", data, format="json").status_code == 422
    assert c.get("/api/v1/portal/tickets/captcha").content.startswith(b"\x89PNG")
    session = c.session
    session[CAPTCHA_SESSION] = ["n", _captcha_digest("n", "ABCDE")]
    session.save()
    c.cookies["ost_api_session"] = session.session_key
    out = c.post("/api/v1/portal/tickets", {**data, "captcha": "abcde"}, format="json")
    assert out.status_code == 201 and out.json()["signed_in"] is False
    c.cookies["ost_api_session"] = session.session_key
    assert c.post("/api/v1/portal/tickets", {**data, "captcha": "abcde"}, format="json").status_code == 422
    assert Ticket.objects.filter(user__default_email__address="gina@example.com").count() == 1


def test_login_required_and_private_topics(topic):
    hidden = HelpTopic.objects.create(topic="Staff only", ispublic=0, flags=2, dept=None, topic_pid=None, sort=2, noautoresp=0, not_selectable=0,
                                      notes="", created=f.NOW, updated=f.NOW)
    c = APIClient()
    data = body(hidden, name="G", email="g@example.com")
    assert c.post("/api/v1/portal/tickets", data, format="json").status_code == 422
    config(clients_only="1")
    assert c.post("/api/v1/portal/tickets", body(topic, name="G", email="g@example.com"), format="json").status_code == 401
    assert FormField.objects.count() == 0


def test_a_topic_form_subject_replaces_the_switched_off_summary(topic):
    config(client_max_logins="20")
    main = Form.objects.get(type="T")
    own = Form.objects.create(type="G", title="Accounts", instructions="", notes="", flags=0, created=f.NOW, updated=f.NOW)
    base = dict(type="text", sort=1, hint="", configuration="", created=f.NOW, updated=f.NOW)
    summary = FormField.objects.create(form=main, name="subject", label="Issue Summary", flags=0x77731, **base)
    mine = FormField.objects.create(form=own, name="subject", label="Θέμα", flags=13057, **base)
    HelpTopicForm.objects.create(topic=topic, form=main, sort=1, extra=json.dumps({"disable": [summary.pk]}))
    HelpTopicForm.objects.create(topic=topic, form=own, sort=2, extra='{"disable":[]}')
    person("a@example.com")
    c = signed("a@example.com")
    assert c.get(f"/api/v1/portal/help-topics/{topic.pk}/form").json()["subject"]["label"] == "Θέμα"

    out = c.post("/api/v1/portal/tickets", body(topic, subject="Twenty accounts"), format="json")
    assert out.status_code == 201, out.content
    assert TicketCdata.objects.get(ticket_id=out.json()["id"]).subject == "Twenty accounts"
    assert FormEntryValue.objects.get(entry__object_id=out.json()["id"], field=mine).value == "Twenty accounts"

    out = c.post("/api/v1/portal/tickets", body(topic, subject=""), format="json")
    assert TicketCdata.objects.get(ticket_id=out.json()["id"]).subject == "General"
