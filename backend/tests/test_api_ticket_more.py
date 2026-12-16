import json

import pytest
from rest_framework.test import APIClient

from osticket.models import (
    Event,
    Role,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEntryMerge,
    ThreadEvent,
    ThreadReferral,
    Ticket,
    TicketCdata,
)
from tests import factories as f

pytestmark = pytest.mark.django_db

ALL = {p: 1 for p in ("ticket.reply", "ticket.close", "ticket.assign", "ticket.edit", "ticket.transfer", "ticket.delete",
                      "ticket.merge", "ticket.link")}


def login(staff):
    c = APIClient(enforce_csrf_checks=True)
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    assert c.post("/api/v1/auth/sessions", {"username": staff.username, "password": f.PASSWORD}, format="json").status_code == 201
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    return c


def role(perms):
    return Role.objects.create(flags=1, name=f"r{Role.objects.count()}", permissions=json.dumps(perms), created=f.NOW, updated=f.NOW)


def with_thread(t, body="Help"):
    th = Thread.objects.create(object_id=t.pk, object_type=Thread.TICKET, created=f.NOW)
    ThreadEntry.objects.create(thread=th, type="M", flags=0, poster="Karen", source="", body=body, format="text",
                               ip_address="", created=f.NOW, updated=f.NOW)
    return th


@pytest.fixture
def w():
    for name in ("created", "closed", "reopened", "assigned", "edited", "transferred", "collab", "overdue", "merged",
                 "linked", "unlinked", "referred", "deleted"):
        Event.objects.get_or_create(name=name)
    support, sales = f.dept("Support"), f.dept("Sales")
    ann = f.staff("ann", support, role=role(ALL))
    f.staff("viewer", support, role=role({}))
    from osticket.models import StaffDeptAccess
    StaffDeptAccess.objects.create(staff=ann, dept=sales, role=ann.role, flags=0)
    karen, bob = f.end_user("Karen Customer", "karen@example.org"), f.end_user("Bob Copy", "bob@example.org")
    open_, closed = f.status("Open"), f.status("Closed", "closed")
    t1 = f.ticket("One", support, status_=open_, user=karen)
    t2 = f.ticket("Two", support, status_=open_, user=bob)
    return dict(ann=ann, support=support, sales=sales, karen=karen, bob=bob, t1=t1, t2=t2, th1=with_thread(t1),
                th2=with_thread(t2, "Other"), open=open_, closed=closed)


def url(t, tail=""):
    return f"/api/v1/tickets/{t.pk}{tail}"


def test_transfer_moves_the_ticket_logs_it_and_posts_the_comment(w):
    r = login(w["ann"]).post(url(w["t1"], "/transfer"), {"department": w["sales"].pk, "comments": "Billing question", "refer": True}, format="json")
    assert r.status_code == 200, r.content
    assert Ticket.objects.get(pk=w["t1"].pk).dept_id == w["sales"].pk
    ev = ThreadEvent.objects.get(event__name="transferred")
    assert ev.data == '{"dept":"Sales"}' and ev.dept_id == w["sales"].pk
    note = ThreadEntry.objects.get(type="N")
    assert note.title == "Ticket transferred from Support to Sales" and note.body == "Billing question"
    assert ThreadReferral.objects.filter(object_id=w["support"].pk, object_type="D").exists()


def test_transfer_to_the_same_department_or_without_permission_is_refused(w):
    c = login(w["ann"])
    assert c.post(url(w["t1"], "/transfer"), {"department": w["support"].pk}, format="json").status_code == 422
    from osticket.models import Staff
    assert login(Staff.objects.get(username="viewer")).post(url(w["t1"], "/transfer"), {"department": w["sales"].pk}, format="json").status_code == 403


def test_a_closed_ticket_is_reopened_by_a_transfer(w):
    from osticket.models import Config
    Config.objects.create(namespace="core", key="default_ticket_status_id", value=str(w["open"].pk), updated=f.NOW)
    Ticket.objects.filter(pk=w["t1"].pk).update(status=w["closed"])
    r = login(w["ann"]).post(url(w["t1"], "/transfer"), {"department": w["sales"].pk}, format="json")
    assert r.status_code == 200 and r.json()["status"]["state"] == "open"


def test_delete_removes_the_ticket_and_what_hangs_on_it(w):
    c = login(w["ann"])
    TicketCdata.objects.filter(ticket=w["t1"]).update(subject="x")
    assert c.delete(url(w["t1"])).status_code == 204
    assert not Ticket.objects.filter(pk=w["t1"].pk).exists()
    assert not Thread.objects.filter(pk=w["th1"].pk).exists() and not ThreadEntry.objects.filter(thread_id=w["th1"].pk).exists()
    assert not TicketCdata.objects.filter(ticket_id=w["t1"].pk).exists()
    assert ThreadEvent.objects.filter(event__name="deleted", thread_id=w["th1"].pk).exists()
    assert c.get(url(w["t1"])).status_code == 404 and Ticket.objects.filter(pk=w["t2"].pk).exists()


def test_delete_needs_the_permission(w):
    from osticket.models import Staff
    assert login(Staff.objects.get(username="viewer")).delete(url(w["t1"])).status_code == 403
    assert Ticket.objects.filter(pk=w["t1"].pk).exists()


def test_requester_and_collaborators(w):
    c = login(w["ann"])
    carol = f.end_user("Carol New", "carol@example.org")
    assert c.post(url(w["t1"], "/collaborators"), {"user": carol.pk}, format="json").status_code == 201
    assert c.post(url(w["t1"], "/collaborators"), {"user": carol.pk}, format="json").status_code == 409
    assert c.post(url(w["t1"], "/collaborators"), {"user": w["karen"].pk}, format="json").status_code == 422  # the owner
    assert [x["user"]["id"] for x in c.get(url(w["t1"], "/collaborators")).json()["results"]] == [carol.pk]
    assert c.put(url(w["t1"], "/requester"), {"user": carol.pk}, format="json").status_code == 200  # becomes the owner
    assert Ticket.objects.get(pk=w["t1"].pk).user_id == carol.pk and not ThreadCollaborator.objects.exists()
    assert c.post(url(w["t1"], "/collaborators"), {"user": w["bob"].pk}, format="json").status_code == 201
    assert c.delete(url(w["t1"], f"/collaborators/{w['bob'].pk}")).status_code == 204
    assert [d for n, d in ((e.event.name, e.data) for e in ThreadEvent.objects.order_by("pk")) if n == "collab"][-1] == '{"del":["Bob Copy"]}'


def test_only_the_manager_flags_overdue(w):
    c = login(w["ann"])
    assert c.patch(url(w["t1"]), {"is_overdue": True}, format="json").status_code == 403
    w["support"].manager = w["ann"]
    w["support"].save()
    assert c.patch(url(w["t1"]), {"is_overdue": True}, format="json").json()["is_overdue"] is True
    assert c.patch(url(w["t1"]), {"is_overdue": False}, format="json").status_code == 422


def test_merge_folds_the_conversation_into_the_parent(w):
    c = login(w["ann"])
    r = c.post(url(w["t1"], "/merge"), {"mode": "combine", "tickets": [w["t2"].number], "close_children_status": w["closed"].pk}, format="json")
    assert r.status_code == 200, r.content
    t1, t2 = Ticket.objects.get(pk=w["t1"].pk), Ticket.objects.get(pk=w["t2"].pk)
    assert t1.flags & 0x10 and t1.flags & 0x1 and t2.ticket_pid_id == t1.pk and t2.flags & 0x1 and not t2.flags & 0x10
    assert t2.status_id == w["closed"].pk
    moved = ThreadEntry.objects.get(body="Other")
    assert moved.thread_id == w["th1"].pk and moved.flags & 0x400 and ThreadEntryMerge.objects.filter(thread_entry=moved).exists()
    assert Thread.objects.get(pk=w["th2"].pk).object_type == "C"
    assert ThreadCollaborator.objects.filter(thread=w["th1"], user=w["bob"]).exists()
    assert {e.event.name for e in ThreadEvent.objects.all()} >= {"merged"}
    assert c.post(url(w["t1"], "/merge"), {"mode": "combine", "tickets": [w["t2"].number]}, format="json").status_code == 422


def test_link_and_unlink(w):
    c = login(w["ann"])
    assert c.post(url(w["t1"], "/merge"), {"mode": "link", "tickets": [w["t2"].number]}, format="json").status_code == 200
    t1, t2 = Ticket.objects.get(pk=w["t1"].pk), Ticket.objects.get(pk=w["t2"].pk)
    assert t2.ticket_pid_id == t1.pk and t2.flags & 0x8 and t1.flags & 0x18 == 0x18
    assert ThreadEntry.objects.get(body="Other").thread_id == w["th2"].pk  # a link moves nothing
    assert c.delete(url(w["t2"], "/merge")).status_code == 200
    t1.refresh_from_db()
    t2.refresh_from_db()
    assert t2.ticket_pid_id is None and not t2.flags & 0x8 and not t1.flags & 0x18
    assert c.delete(url(w["t2"], "/merge")).status_code == 422
