import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from api import field_files
from api.exports import form_uploads
from osticket.models import Attachment, Form, FormEntry, FormEntryValue, FormField, Ticket
from tests import factories as f
from tests.test_api_ticket_more import ALL, login, role
from tests.test_portal_account import person
from tests.test_portal_open import body, topic  # noqa: F401
from tests.test_portal_tickets import signed

pytestmark = pytest.mark.django_db

SHOWN = 0x1 | 0x100 | 0x200 | 0x1000 | 0x2000  # enabled, seen and changed by users and agents


def upload(name="a.pdf", data=b"%PDF-1", mime="application/pdf"):
    return SimpleUploadedFile(name, data, mime)


def scan_field(**config):
    form = Form.objects.get(type="T")
    return FormField.objects.create(form=form, type="files", label="Scan", name="scan", flags=SHOWN, sort=9, hint="",
                                    configuration=json.dumps({"extensions": "pdf", "max": 2} | config), created=f.NOW,
                                    updated=f.NOW)


def token(c, *args):
    r = c.post("/api/v1/uploads", {"file": upload(*args)}, format="multipart")
    assert r.status_code == 201, r.content
    return r.json()["results"][0]["token"]


def test_an_agent_fills_changes_and_downloads_an_upload_field(topic):  # noqa: F811
    field = scan_field()
    ann = f.staff("ann", topic.dept, role=role(ALL))
    c = login(ann)
    karen = f.end_user()
    data = {"user": karen.pk, "topic": topic.pk, "subject": "x", "text": "y"}
    wrong = c.post("/api/v1/tickets", data | {"fields": {str(field.pk): [token(c, "a.exe", b"MZ", "application/x-msdownload")]}},
                   format="json")
    assert wrong.status_code == 422, wrong.content
    r = c.post("/api/v1/tickets", data | {"fields": {str(field.pk): [token(c)]}}, format="json")
    assert r.status_code == 201, r.content
    ticket = Ticket.objects.get()
    [att] = form_uploads("T", ticket.pk)
    entry = FormEntry.objects.get(object_id=ticket.pk, form=field.form)
    assert att.object_id == field_files.owner(field.pk, entry.pk)

    shown = next(x for g in c.get(f"/api/v1/tickets/{ticket.pk}/fields").json()["forms"] for x in g["fields"] if x["label"] == "Scan")
    assert shown["kind"] == "files" and shown["editable"] and shown["display"] == "a.pdf"
    got = c.get(shown["value"][0]["url"])
    assert got.status_code == 200 and got.content == b"%PDF-1"

    url = f"/api/v1/tickets/{ticket.pk}/fields/{field.pk}"
    both = c.patch(url, {"value": [str(att.file_id), token(c, "b.pdf", b"%PDF-2")]}, format="json")
    assert both.status_code == 200 and len(form_uploads("T", ticket.pk)) == 2, both.content
    three = [str(a.file_id) for a in form_uploads("T", ticket.pk)] + [token(c, "c.pdf", b"%PDF-3")]
    assert c.patch(url, {"value": three}, format="json").status_code == 422
    assert c.patch(url, {"value": []}, format="json").status_code == 200 and not form_uploads("T", ticket.pk)
    c.patch(url, {"value": [token(c)]}, format="json")
    field_files.delete(FormEntry.objects.all())
    assert not Attachment.objects.filter(type="E").exists()


def test_a_user_sends_files_with_a_ticket_and_edits_them(topic):  # noqa: F811
    field = scan_field(size=10)
    person("a@example.com")
    c = signed("a@example.com")
    offered = c.get(f"/api/v1/portal/help-topics/{topic.pk}/form").json()["groups"][0]["fields"]
    assert offered[0]["kind"] == "files" and offered[0]["editable"]
    part = f"field-{field.pk}"
    big = c.post("/api/v1/portal/tickets", body(topic, **{part: upload(data=b"x" * 11)}), format="multipart")
    assert big.status_code == 413 and not Ticket.objects.exists()
    guess = c.post("/api/v1/portal/tickets", body(topic, fields={str(field.pk): ["1.abc"]}), format="json")
    assert guess.status_code == 201 and not Attachment.objects.filter(type="E").exists()  # only files that were sent count
    Ticket.objects.all().delete()
    r = c.post("/api/v1/portal/tickets", body(topic, **{part: upload()}), format="multipart")
    assert r.status_code == 201, r.content
    ticket = Ticket.objects.get()
    page = c.get(f"/api/v1/portal/tickets/{ticket.pk}").json()
    edit = page["edit_fields"][0] if "edit_fields" in page else next(v for v in page.values() if isinstance(v, list) and v and
                                                                     isinstance(v[0], dict) and v[0].get("kind") == "files")[0]
    held = edit["value"][0]
    assert c.get(held["url"]).content == b"%PDF-1"
    out = c.patch(f"/api/v1/portal/tickets/{ticket.pk}",
                  {"fields": json.dumps({str(field.pk): [held["id"]]}), part: upload("b.pdf", b"%PDF-2")}, format="multipart")
    assert out.status_code == 200, out.content
    names = json.loads(FormEntryValue.objects.get(field=field, entry__object_id=ticket.pk).value).values()
    assert sorted(names) == ["a.pdf", "b.pdf"]
