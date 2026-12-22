import json

import pytest

from osticket.models import (
    Config,
    Content,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    Note,
    Organization,
    Staff,
    Ticket,
    User,
    UserAccount,
    UserCdata,
    UserEmail,
)
from tests import factories as f
from tests.test_api_ticket_more import login, role, with_thread
from tests.test_mail import client as mail_client
from tests.test_mail import mailworld  # noqa: F401

pytestmark = pytest.mark.django_db

ALL = ("user.dir", "user.create", "user.edit", "user.delete", "user.manage", "org.create", "org.edit", "org.delete")


def forms():
    """osTicket's own contact and organization forms, with its field flags."""
    user = Form.objects.create(pk=1, type="U", flags=0, title="Contact Information", name="", created=f.NOW, updated=f.NOW)
    org = Form.objects.create(pk=4, type="O", flags=0, title="Organization Information", name="", created=f.NOW, updated=f.NOW)
    for form, kind, name, label, flags, sort in (
            (user, "text", "email", "Email Address", 0x777B3, 1), (user, "text", "name", "Full Name", 0x777B3, 2),
            (user, "phone", "phone", "Phone Number", 0x3301, 3), (user, "memo", "notes", "Internal Notes", 0x3001, 4),
            (org, "text", "name", "Name", 0x777B3, 1), (org, "phone", "phone", "Phone", 0x3301, 2)):
        FormField.objects.create(form=form, type=kind, name=name, label=label, flags=flags, sort=sort,
                                 configuration="{}", created=f.NOW, updated=f.NOW)


def agent(name="ann", perms=ALL, **kw):
    return f.staff(name, f.dept(f"Support {name}"), role=role({"ticket.delete": 1}),
                   permissions=json.dumps({p: 1 for p in perms}), **kw)


@pytest.fixture
def c():
    forms()
    return login(agent())


def phone_id():
    return str(FormField.objects.get(form=1, name="phone").pk)


def make_user(c, name="Karen Customer", email="karen@example.org", **values):
    return c.post("/api/v1/users", {"name": name, "email": email, "values": values}, format="json")


def test_the_directory_needs_its_permission_even_for_an_administrator():
    forms()
    c = login(agent(perms=(), isadmin=True))
    assert c.get("/api/v1/users").status_code == 403
    assert c.get("/api/v1/organizations").status_code == 403


def test_a_user_is_added_listed_searched_and_edited(c):
    r = make_user(c, "Customer, Karen", phone="5551234")
    assert r.status_code == 201, r.content
    body = r.json()
    assert body["name"] == "Karen Customer" and body["status"] == "Guest" and body["account"] is None
    assert UserCdata.objects.get(user_id=body["id"]).phone == "5551234"
    assert make_user(c, email="KAREN@example.org").status_code == 422
    for q in ("karen@", "555", "Customer"):
        assert [u["id"] for u in c.get(f"/api/v1/users?q={q}").json()["results"]] == [body["id"]]
    r = c.patch(f"/api/v1/users/{body['id']}", {"values": {"email": "k@example.org", phone_id(): "777"}}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["email"] == "k@example.org"
    assert UserEmail.objects.get(user_id=body["id"]).address == "k@example.org"
    assert UserCdata.objects.get(user_id=body["id"]).phone == "777"
    assert c.patch(f"/api/v1/users/{body['id']}", {"values": {"nope": 1}}, format="json").status_code == 422


def test_a_note_is_cleaned_before_it_is_kept(c):
    uid = make_user(c).json()["id"]
    r = c.post(f"/api/v1/users/{uid}/notes", {"note": "<p>Calls often<script>alert(1)</script></p>"}, format="json")
    assert r.status_code == 201
    assert r.json()["notes"][0]["body"] == "<p>Calls often</p>"
    assert Note.objects.get().ext_id == f"U{uid}"
    assert c.post(f"/api/v1/users/{uid}/notes", {"note": "<p> </p>"}, format="json").status_code == 422


def test_an_account_is_registered_locked_and_given_a_password(mailworld):  # noqa: F811
    forms()
    for kind in ("registration-client", "pwreset-client"):
        Content.objects.create(type=kind, name="Access", body="%{user.name.first} %{company.name} %{link}", isactive=1, created=f.NOW, updated=f.NOW)
    about = Form.objects.create(type="C", flags=0, title="Company Information", name="", created=f.NOW, updated=f.NOW)
    field = FormField.objects.create(form=about, type="text", name="name", label="Name", flags=0, sort=1,
                                     configuration="{}", created=f.NOW, updated=f.NOW)
    entry = FormEntry.objects.create(form=about, object_id=None, object_type="C", sort=1, created=f.NOW, updated=f.NOW)
    FormEntryValue.objects.create(entry=entry, field=field, value="Uni Desk")
    w = mailworld
    c = mail_client(agent("boss"))
    uid = w["t"].user_id
    r = c.post(f"/api/v1/users/{uid}/account", format="json")
    assert r.status_code == 201, r.content
    assert r.json()["status"] == "Locked (Pending Activation)"
    token = Config.objects.get(namespace="pwreset").key
    text = w["sent"][0][0].get_body(("plain", "html")).get_content()
    assert token in text and "Karen Uni Desk" in text
    assert Config.objects.get(namespace="pwreset").value == f"c{uid}"
    r = c.put(f"/api/v1/users/{uid}/account", {"username": "karen", "password": "a long enough passphrase"}, format="json")
    assert r.json()["status"] == "Active (Registered)"
    assert UserAccount.objects.get().passwd.startswith("$2y$")  # the PHP portal has to read it
    r = c.patch(f"/api/v1/users/{uid}/account", {"locked": True}, format="json")
    assert r.json()["status"] == "Locked (Administrative)"
    assert c.post(f"/api/v1/users/{uid}/password-reset").status_code == 204
    assert c.post(f"/api/v1/users/{uid}/activation").status_code == 422
    assert c.put(f"/api/v1/users/{uid}/account", {"username": "a@b.org"}, format="json").status_code == 422


def test_a_user_with_tickets_is_only_removed_with_them(c):
    uid = make_user(c).json()["id"]
    user = User.objects.get(pk=uid)
    dept = Staff.objects.get(username="ann").dept
    t = f.ticket("Broken", dept, user=user)
    with_thread(t)
    assert c.get(f"/api/v1/users/{uid}").json()["tickets"][0]["subject"] == "Broken"
    r = c.delete(f"/api/v1/users/{uid}")
    assert r.status_code == 409 and r.json()["tickets"] == 1
    r = c.delete(f"/api/v1/users/{uid}", {"delete_tickets": True}, format="json")
    assert r.status_code == 204, r.content
    assert not User.objects.filter(pk=uid).exists() and not Ticket.objects.filter(pk=t.pk).exists()
    assert not UserEmail.objects.filter(user_id=uid).exists() and not FormEntry.objects.filter(object_id=uid).exists()


def test_import_is_all_or_nothing_and_updates_existing_addresses(c):
    make_user(c)
    r = c.post("/api/v1/users/import", {"text": "Bob Builder, bob@example.org\nNo Mail, nope"}, format="json")
    assert r.status_code == 422 and r.json()["row"] == 2
    assert not UserEmail.objects.filter(address="bob@example.org").exists()
    text = "Bob Builder, bob@example.org\nKaren Smith, karen@example.org"
    assert c.post("/api/v1/users/import", {"text": text}, format="json").json() == {"imported": 2}
    assert User.objects.get(emails__address="karen@example.org").name == "Karen Smith"
    out = c.get("/api/v1/users/export").content.decode("utf-8-sig")
    assert out.splitlines()[0] == "Name,Organization,Email,Phone Number,Internal Notes"
    assert "Bob Builder,,bob@example.org,," in out


def test_organizations_members_and_settings(c):
    r = c.post("/api/v1/organizations", {"values": {"name": "Acme", "phone": "111"}}, format="json")
    assert r.status_code == 201, r.content
    org = r.json()["id"]
    assert c.post("/api/v1/organizations", {"values": {"name": "acme"}}, format="json").status_code == 422
    r = c.patch(f"/api/v1/organizations/{org}", {"domain": "acme.org", "sharing": "all", "collaborate_all": True,
                                                  "values": {"name": "Acme Ltd"}}, format="json")
    assert r.status_code == 200, r.content
    assert (r.json()["name"], r.json()["sharing"], r.json()["collaborate_all"]) == ("Acme Ltd", "all", True)
    assert Organization.objects.get().status == 0x11
    assert c.patch(f"/api/v1/organizations/{org}", {"manager": "s999"}, format="json").status_code == 422
    uid = make_user(c, email="x@acme.org").json()["id"]
    assert User.objects.get(pk=uid).org_id == org
    r = c.patch(f"/api/v1/organizations/{org}", {"primary_contacts": [uid]}, format="json")
    assert r.json()["members"][0]["primary"] is True
    assert c.get("/api/v1/organizations?ordering=-users").json()["results"][0]["users"] == 1
    assert c.delete(f"/api/v1/organizations/{org}/users/{uid}").status_code == 204
    assert User.objects.get(pk=uid).status == 0
    assert c.post(f"/api/v1/organizations/{org}/users", {"user": uid}, format="json").status_code == 201
    assert c.put(f"/api/v1/users/{uid}/organization", {"organization": None}, format="json").json()["organization"] is None
    assert c.delete(f"/api/v1/organizations/{org}").status_code == 204
    assert not Organization.objects.exists() and User.objects.get(pk=uid).org_id is None
