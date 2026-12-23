import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import F

from api import files
from osticket.models import Attachment, Department, Event, Role, Task, ThreadEntry, Ticket
from tests import factories as f
from tests.test_api_ticket_more import topic_setup
from tests.test_mail import client, mailworld  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def desk(mailworld):  # noqa: F811
    w = mailworld
    w["open"] = f.status("Open", "open")
    for name in ("created", "assigned", "edited", "collab"):
        Event.objects.get_or_create(name=name)
    w["topic"] = topic_setup(w)
    w["ann"].role = Role.objects.create(flags=1, name="all", permissions=json.dumps(
        {"ticket.create": 1, "task.create": 1, "ticket.reply": 1}), created=f.NOW, updated=f.NOW)
    w["ann"].save()
    Department.objects.update(flags=F("flags").bitor(4))
    w["entry"] = ThreadEntry.objects.create(
        thread=w["thread"], type="M", flags=1, user=w["t"].user, poster="Karen", source="Web", body="The fan is loud",
        format="text", ip_address="", created=f.NOW, updated=f.NOW)
    stored = files.store("noise.txt", SimpleUploadedFile("noise.txt", b"brrr").read(), "text/plain")
    Attachment.objects.create(object_id=w["entry"].pk, type="H", file=stored, name=None, inline=0, lang=None)
    return w


def files_of(entry):
    return [a.file.name for a in Attachment.objects.filter(type="H", object_id=entry.pk)]


def test_the_message_seeds_the_form(desk):
    seed = client(desk["ann"]).get(f"/api/v1/thread-entries/{desk['entry'].pk}/seed").json()
    assert seed["text"] == "The fan is loud" and seed["user"]["email"] == "karen@example.org"
    assert [x["name"] for x in seed["files"]] == ["noise.txt"]
    stranger = f.staff("bob", f.dept("Payroll"))
    assert client(stranger).get(f"/api/v1/thread-entries/{desk['entry'].pk}/seed").status_code == 404


def test_a_ticket_from_a_message_takes_its_files_and_links_both(desk):
    body = {"user": desk["t"].user_id, "topic": desk["topic"].pk, "source": "Phone", "subject": "Fan",
            "text": "The fan is loud", "from_entry": desk["entry"].pk}
    response = client(desk["ann"]).post("/api/v1/tickets", body, format="json")
    assert response.status_code == 201, response.content
    new = Ticket.objects.get(pk=response.json()["id"])
    first = ThreadEntry.objects.get(thread__object_id=new.pk, thread__object_type="T", type="M")
    assert files_of(first) == ["noise.txt"]
    note = ThreadEntry.objects.get(thread__object_id=new.pk, thread__object_type="T", type="N")
    assert f"#/ticket/{desk['t'].pk}" in note.body
    back = ThreadEntry.objects.filter(thread=desk["thread"], type="N").get()
    assert f"#/ticket/{new.pk}" in back.body


def test_a_task_from_a_message_takes_its_files(desk):
    body = {"ticket": desk["t"].pk, "title": "Fan", "description": "The fan is loud", "from_entry": desk["entry"].pk}
    response = client(desk["ann"]).post("/api/v1/tasks", body, format="json")
    assert response.status_code == 201, response.content
    task = Task.objects.get(pk=response.json()["id"])
    first = ThreadEntry.objects.get(thread__object_id=task.pk, thread__object_type="A", type="M")
    assert task.object_id == desk["t"].pk and files_of(first) == ["noise.txt"]


def test_a_task_message_is_edited_by_its_author_only(desk):
    agent = client(desk["ann"])
    task = agent.post("/api/v1/tasks", {"ticket": desk["t"].pk, "title": "Fan", "description": "Lowd"}, format="json").json()["id"]
    entry = agent.get(f"/api/v1/tasks/{task}").json()["thread"]["entries"][0]
    assert entry["editable"]
    url = f"/api/v1/tasks/{task}/entries/{entry['id']}"
    assert agent.get(url).json()["body"] == "Lowd"
    saved = agent.put(url, {"body": "Loud"}, format="json")
    assert saved.status_code == 200, saved.content
    shown = saved.json()["task"]["thread"]["entries"]
    assert [e["body"] for e in shown] == ["Loud"]
    other = f.staff("cat", desk["support"])
    assert client(other).get(f"/api/v1/tasks/{task}/entries/{shown[0]['id']}").status_code == 403
