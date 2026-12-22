import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from osticket.models import Form, FormEntry, FormField, Thread, ThreadEntry, Ticket
from tests import factories as f
from tests.test_portal_account import NEW, PASSWORD, config, person

pytestmark = pytest.mark.django_db


def opened(user, **kw):
    ticket = f.ticket(user=user, dept_=f.dept(), **kw)
    thread = Thread.objects.create(object_id=ticket.pk, object_type="T", created=f.NOW)
    for kind, body in (("M", "my question"), ("N", "internal secret"), ("R", "the answer")):
        ThreadEntry.objects.create(thread=thread, pid=None, staff=None, user=user if kind == "M" else None, type=kind, flags=0,
                                   poster="P", source="Web", body=body, format="text", ip_address="", created=f.NOW, updated=f.NOW)
    return ticket


def signed(email):
    c = APIClient()
    c.post("/api/v1/portal/sessions", {"username": email, "password": PASSWORD}, format="json")
    return c


def test_users_see_their_tickets_and_no_notes():
    mine, _ = person("a@example.com")
    other, _ = person("b@example.com")
    ticket, theirs = opened(mine), opened(other)
    c = signed("a@example.com")
    listed = c.get("/api/v1/portal/tickets").json()
    assert [r["id"] for r in listed["results"]] == [ticket.pk] and listed["open"] == 1
    page = c.get(f"/api/v1/portal/tickets/{ticket.pk}").json()
    assert [i["type"] for i in page["thread"] if i["kind"] == "entry"] == ["message", "response"]
    assert "internal secret" not in str(page)
    assert c.get(f"/api/v1/portal/tickets/{theirs.pk}").status_code == 404
    assert c.post(f"/api/v1/portal/tickets/{theirs.pk}/entries", {"text": "x"}, format="json").status_code == 404
    assert APIClient().get("/api/v1/portal/tickets").status_code == 401


def test_reply_with_a_file(monkeypatch):
    mine, _ = person("a@example.com")
    ticket = opened(mine)
    c = signed("a@example.com")
    url = f"/api/v1/portal/tickets/{ticket.pk}/entries"
    assert c.post(url, {"text": "  "}, format="json").status_code == 422
    out = c.post(url, {"text": "more <b>detail</b>", "file": SimpleUploadedFile("log.txt", b"boom", "text/plain")},
                 format="multipart")
    assert out.status_code == 201, out.content
    last = [i for i in out.json()["thread"] if i["kind"] == "entry"][-1]
    assert "<b>" not in last["html"] and last["mine"] and last["files"][0]["name"] == "log.txt"
    assert c.get(last["files"][0]["url"]).content == b"boom"
    assert Ticket.objects.get(pk=ticket.pk).isanswered is False


def test_guests_are_held_to_one_ticket():
    config(client_verify_email="0")
    mine, _ = person("a@example.com", status=None)
    first, second = opened(mine), opened(mine)
    c = APIClient()
    c.post("/api/v1/portal/sessions", {"email": "a@example.com", "number": first.number}, format="json")
    assert c.get("/api/v1/portal/tickets").json() == {"guest_ticket": first.pk}
    assert c.get(f"/api/v1/portal/tickets/{first.pk}").status_code == 200
    assert c.get(f"/api/v1/portal/tickets/{second.pk}").status_code == 404
    assert c.get("/api/v1/portal/me").status_code == 403


def test_profile_and_password():
    user, account = person("a@example.com")
    c = signed("a@example.com")
    assert c.get("/api/v1/portal/me").json()["email"] == "a@example.com"
    bad = c.patch("/api/v1/portal/me", {"current_password": "no", "new_password": NEW}, format="json")
    assert bad.status_code == 422
    out = c.patch("/api/v1/portal/me", {"name": "Pat New", "current_password": PASSWORD, "new_password": NEW}, format="json")
    assert out.status_code == 200 and out.json()["name"] == "Pat New"
    assert c.get("/api/v1/portal/session").json()["user"]["id"] == user.pk
    assert signed("a@example.com").get("/api/v1/portal/session").json()["user"] is None


def test_the_owner_edits_open_fields():
    mine, _ = person("a@example.com")
    ticket = opened(mine)
    form = Form.objects.create(type="T", title="Extra", instructions="", notes="", flags=0, created=f.NOW, updated=f.NOW)
    field = FormField.objects.create(form=form, flags=0x1 | 0x100 | 0x200 | 0x400, type="text", label="Room", name="room",
                                     configuration="", sort=1, hint="", created=f.NOW, updated=f.NOW)
    FormEntry.objects.create(form=form, object_id=ticket.pk, object_type="T", sort=1, created=f.NOW, updated=f.NOW)
    c = signed("a@example.com")
    url = f"/api/v1/portal/tickets/{ticket.pk}"
    assert c.get(url).json()["edit_fields"][0]["label"] == "Room"
    assert c.patch(url, {"fields": {str(field.pk): ""}}, format="json").status_code == 422
    out = c.patch(url, {"fields": {str(field.pk): "B12"}}, format="json")
    assert out.status_code == 200 and out.json()["sections"][0]["rows"][0]["html"] == "B12"
