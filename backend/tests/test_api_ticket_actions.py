import json

import pytest
from rest_framework.test import APIClient

from osticket.models import Event, Role, Thread, ThreadEntry, ThreadEvent, Ticket
from tests import factories as f

pytestmark = pytest.mark.django_db

ALL = {"ticket.reply": 1, "ticket.close": 1, "ticket.assign": 1, "ticket.edit": 1, "ticket.release": 1, "ticket.markanswered": 1}


def login(staff):
    c = APIClient(enforce_csrf_checks=True)
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    assert c.post("/api/v1/auth/sessions", {"username": staff.username, "password": f.PASSWORD}, format="json").status_code == 201
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])  # the token changes at sign-in
    return c


def role(perms):
    return Role.objects.create(flags=1, name=f"r{Role.objects.count()}", permissions=json.dumps(perms), created=f.NOW, updated=f.NOW)


@pytest.fixture
def world():
    for name in ("created", "closed", "reopened", "assigned", "edited"):
        Event.objects.get_or_create(name=name)
    support = f.dept("Support")
    ann = f.staff("ann", support, role=role(ALL))
    bob = f.staff("bob", support, role=role(ALL))
    viewer = f.staff("viewer", support, role=role({}))
    open_, closed = f.status("Open"), f.status("Closed", "closed")
    t = f.ticket("Mine", support, status_=open_)
    thread = Thread.objects.create(object_id=t.pk, object_type=Thread.TICKET, created=f.NOW)
    ThreadEntry.objects.create(thread=thread, type="M", flags=0, poster="Karen", source="", body="Help", format="text",
                               ip_address="", created=f.NOW, updated=f.NOW)
    return dict(ann=ann, bob=bob, viewer=viewer, t=t, thread=thread, open=open_, closed=closed, dept=support)


def url(t, tail=""):
    return f"/api/v1/tickets/{t.pk}{tail}"


def events(thread):
    return [(e.event.name, e.data) for e in ThreadEvent.objects.filter(thread=thread).order_by("pk")]


def test_a_reply_is_stored_answers_the_message_and_claims_the_ticket(world):
    r = login(world["ann"]).post(url(world["t"], "/entries"), {"type": "response", "body": "We fixed <it> now"}, format="json")
    assert r.status_code == 201, r.content
    e = ThreadEntry.objects.get(pk=r.json()["entry"]["id"])
    assert (e.type, e.format, e.body, e.staff_id) == ("R", "text", "We fixed &lt;it&gt; now", world["ann"].pk)
    assert e.pid_id is not None
    t = Ticket.objects.get(pk=world["t"].pk)
    assert t.isanswered and t.staff_id == world["ann"].pk
    assert Thread.objects.get(pk=world["thread"].pk).lastresponse is not None


def test_a_short_reply_is_refused_but_a_short_note_is_fine(world):
    c = login(world["ann"])
    r = c.post(url(world["t"], "/entries"), {"type": "response", "body": "ok"}, format="json")
    assert r.status_code == 422 and "body" in r.json()["errors"]
    assert c.post(url(world["t"], "/entries"), {"type": "note", "body": "ok"}, format="json").status_code == 201
    assert not Ticket.objects.get(pk=world["t"].pk).isanswered


def test_an_empty_note_needs_a_title(world):
    c = login(world["ann"])
    assert c.post(url(world["t"], "/entries"), {"type": "note", "body": ""}, format="json").status_code == 422
    assert c.post(url(world["t"], "/entries"), {"type": "note", "body": "", "title": "Call"}, format="json").status_code == 201


def test_without_the_reply_permission_nothing_is_written(world):
    r = login(world["viewer"]).post(url(world["t"], "/entries"), {"type": "response", "body": "long enough text here"}, format="json")
    assert r.status_code == 403
    assert ThreadEntry.objects.filter(type="R").count() == 0


def test_closing_and_reopening_leave_events_and_annul_the_close(world):
    c = login(world["ann"])
    r = c.patch(url(world["t"]), {"status": world["closed"].pk}, format="json")
    assert r.status_code == 200 and r.json()["status"]["state"] == "closed"
    assert Ticket.objects.get(pk=world["t"].pk).closed is not None
    r = c.patch(url(world["t"]), {"status": world["open"].pk}, format="json")
    assert r.status_code == 200
    t = Ticket.objects.get(pk=world["t"].pk)
    assert t.closed is None and t.reopened is not None
    assert [name for name, _ in events(world["thread"])] == ["closed", "reopened"]
    assert ThreadEvent.objects.get(event__name="closed").annulled == 1


def test_closing_needs_the_close_permission(world):
    support = world["dept"]
    limited = f.staff("limited", support, role=role({"ticket.assign": 1}))
    r = login(limited).patch(url(world["t"]), {"status": world["closed"].pk}, format="json")
    assert r.status_code == 403


def test_assign_to_an_agent_then_a_team_then_nobody(world):
    c = login(world["ann"])
    r = c.patch(url(world["t"]), {"assignee": {"staff": world["bob"].pk}}, format="json")
    assert r.status_code == 200 and r.json()["assignee"]["id"] == world["bob"].pk
    team = f.team("Night", [world["bob"]])
    team.flags = 1
    team.save()
    assert c.patch(url(world["t"]), {"assignee": {"team": team.pk}}, format="json").status_code == 200
    t = Ticket.objects.get(pk=world["t"].pk)
    assert t.staff_id is None and t.team_id == team.pk
    assert c.patch(url(world["t"]), {"assignee": None}, format="json").status_code == 200
    t.refresh_from_db()
    assert t.staff_id is None and t.team_id is None
    assert [d for n, d in events(world["thread"]) if n == "assigned"] == [json.dumps({"staff": world["bob"].pk}, separators=(",", ":")), json.dumps({"team": team.pk}, separators=(",", ":"))]


def test_assigning_to_yourself_is_a_claim(world):
    r = login(world["ann"]).patch(url(world["t"]), {"assignee": {"staff": world["ann"].pk}}, format="json")
    assert r.status_code == 200
    assert events(world["thread"])[-1] == ("assigned", '{"claim":true}')


def test_an_agent_on_vacation_cannot_be_assigned(world):
    world["bob"].onvacation = True
    world["bob"].save()
    r = login(world["ann"]).patch(url(world["t"]), {"assignee": {"staff": world["bob"].pk}}, format="json")
    assert r.status_code == 422


def test_bulk_reports_each_ticket_on_its_own(world):
    other = f.ticket("Other dept", f.dept("Sales"), status_=world["open"])
    r = login(world["ann"]).post("/api/v1/tickets/bulk", {"ids": [world["t"].pk, other.pk, 99999], "status": world["closed"].pk}, format="json")
    assert r.status_code == 200
    body = r.json()
    assert body["done"] == 1 and sorted(x["id"] for x in body["failed"]) == [other.pk, 99999]


def test_a_ticket_locked_by_someone_else_stops_a_reply(world):
    from datetime import timedelta

    from django.utils import timezone

    from osticket.models import Config, Lock
    for key, value in (("autolock_minutes", "3"), ("ticket_lock", "2")):
        Config.objects.create(namespace="core", key=key, value=value, updated=f.NOW)
    lock = Lock.objects.create(staff=world["bob"], expire=timezone.now() + timedelta(minutes=5), code="x", created=f.NOW)
    Ticket.objects.filter(pk=world["t"].pk).update(lock=lock)
    r = login(world["ann"]).post(url(world["t"], "/entries"), {"type": "note", "body": "hello"}, format="json")
    assert r.status_code == 409


def test_options_and_ticket_can(world):
    c = login(world["ann"])
    o = c.get(url(world["t"], "/options")).json()
    assert {a["id"] for a in o["agents"]} >= {world["ann"].pk, world["bob"].pk}
    assert o["can"]["reply"] is True
    assert login(world["viewer"]).get(url(world["t"])).json()["can"]["reply"] is False


def test_nothing_changes_without_csrf(world):
    c = login(world["ann"])
    c.credentials()
    assert c.patch(url(world["t"]), {"status": world["closed"].pk}, format="json").status_code == 403


def test_the_lock_is_taken_while_replying_and_let_go_after(world):
    from osticket.models import Config, Lock
    for key, value in (("autolock_minutes", "3"), ("ticket_lock", "2")):
        Config.objects.create(namespace="core", key=key, value=value, updated=f.NOW)
    assert login(world["ann"]).post(url(world["t"], "/entries"), {"type": "note", "body": "hello"}, format="json").status_code == 201
    assert not Lock.objects.exists() and Ticket.objects.get(pk=world["t"].pk).lock_id is None


def test_opening_a_ticket_takes_the_lock_in_on_view_mode_and_shows_it(world):
    from osticket.models import Config
    for key, value in (("autolock_minutes", "3"), ("ticket_lock", "1")):
        Config.objects.create(namespace="core", key=key, value=value, updated=f.NOW)
    body = login(world["ann"]).get(url(world["t"])).json()
    assert body["lock"]["mine"] is True and body["lock"]["by"] == "Ann Agent"
    other = login(world["bob"]).get(url(world["t"])).json()
    assert other["lock"]["mine"] is False


def test_canned_response_gets_the_ticket_variables(world):
    from osticket.models import CannedResponse
    c = CannedResponse.objects.create(dept=None, isenabled=1, title="Hi", response="Hello %{ticket.name.first}, ticket #%{ticket.number} - %{staff.name}",
                                      lang="en_US", created=f.NOW, updated=f.NOW)
    user = f.end_user("Karen Customer", "karen@example.org")
    world["t"].user = user
    world["t"].save()
    r = login(world["ann"]).get(url(world["t"], f"/canned-responses/{c.pk}")).json()
    assert r["text"] == f"Hello Karen, ticket #{world['t'].number} - Ann Agent"
    assert login(world["ann"]).get(url(world["t"], "/canned-responses/9999")).status_code == 404
