import pytest
from rest_framework.test import APIClient

from osticket.models import StaffDeptAccess, Thread, ThreadEntry
from tests import factories as f

pytestmark = pytest.mark.django_db


def login(staff, password=f.PASSWORD):
    c = APIClient(enforce_csrf_checks=True)
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    assert c.post("/api/v1/auth/sessions", {"username": staff.username, "password": password}, format="json").status_code == 201
    return c


def numbers(response):
    assert response.status_code == 200, response.content
    return {t["number"] for t in response.json()["results"]}


@pytest.fixture
def world():
    support, sales = f.dept("Support"), f.dept("Sales")
    ann = f.staff("ann", support)
    bob = f.staff("bob", sales)
    mine = f.ticket("Mine", support)
    other = f.ticket("Sales ticket", sales)
    assigned_elsewhere = f.ticket("Assigned to Ann in Sales", sales, staff_=ann)
    return dict(support=support, sales=sales, ann=ann, bob=bob, mine=mine, other=other, ae=assigned_elsewhere)


def test_nobody_signed_in_gets_401(client=None):
    r = APIClient().get("/api/v1/tickets")
    assert r.status_code == 401 and r["Content-Type"] == "application/problem+json"


def test_an_agent_sees_their_departments_and_what_is_assigned_to_them(world):
    ann = login(world["ann"])
    assert numbers(ann.get("/api/v1/tickets")) == {world["mine"].number, world["ae"].number}
    bob = login(world["bob"])
    assert numbers(bob.get("/api/v1/tickets")) == {world["other"].number, world["ae"].number}


def test_assigned_only_agents_see_just_their_own(world):
    world["ann"].assigned_only = True
    world["ann"].save()
    assert numbers(login(world["ann"]).get("/api/v1/tickets")) == {world["ae"].number}


def test_extra_departments_managed_departments_and_sub_departments(world):
    StaffDeptAccess.objects.create(staff=world["ann"], dept=world["sales"], role=None, flags=0)
    assert numbers(login(world["ann"]).get("/api/v1/tickets")) == {t.number for t in (world["mine"], world["other"], world["ae"])}
    child = f.dept("Support / VIP", path=f"/{world['support'].pk}/99/", pid=world["support"])
    child.path = f"/{world['support'].pk}/{child.pk}/"
    child.save()
    vip = f.ticket("VIP", child)
    assert vip.number in numbers(login(world["ann"]).get("/api/v1/tickets"))  # parent department includes children
    manager = f.staff("mia", None)
    world["sales"].manager = manager
    world["sales"].save()
    assert world["other"].number in numbers(login(manager).get("/api/v1/tickets"))


def test_team_assignment_gives_access(world):
    t = f.team(members=[world["ann"]])
    lonely = f.ticket("For the night shift", world["sales"], team=t)
    ann_sees = numbers(login(world["ann"]).get("/api/v1/tickets"))
    assert lonely.number in ann_sees and world["other"].number not in ann_sees


def test_archived_and_deleted_tickets_are_not_listed_through_assignment(world):
    gone = f.ticket("Gone", world["sales"], staff_=world["ann"], status_=f.status("Archived", "archived"))
    r = login(world["ann"]).get("/api/v1/tickets?status=any")
    assert gone.number not in numbers(r)
    assert login(world["ann"]).get(f"/api/v1/tickets/{gone.pk}").status_code == 404


def test_filters_search_ordering_and_the_envelope(world):
    closed = f.ticket("Old problem", world["support"], status_=f.status("Closed", "closed"))
    c = login(world["ann"])
    assert numbers(c.get("/api/v1/tickets?status=closed")) == {closed.number}
    assert numbers(c.get("/api/v1/tickets?status=any")) == {t.number for t in (world["mine"], world["ae"], closed)}
    assert numbers(c.get("/api/v1/tickets?assignee=me")) == {world["ae"].number}
    assert numbers(c.get("/api/v1/tickets?q=mine")) == {world["mine"].number}
    assert numbers(c.get(f"/api/v1/tickets?q={world['ae'].number[:5]}")) >= {world["ae"].number}
    body = c.get("/api/v1/tickets?ordering=number&page_size=1").json()
    assert set(body) == {"count", "next", "previous", "results"} and body["count"] == 2 and len(body["results"]) == 1
    assert body["next"] and "page=2" in body["next"] and body["previous"] is None
    assert c.get("/api/v1/tickets?page_size=1000").json()["results"]  # capped, not an error


@pytest.mark.parametrize("query", ["status=sideways", "ordering=passwd", "assignee=everyone"])
def test_bad_parameters_are_422(world, query):
    r = login(world["ann"]).get(f"/api/v1/tickets?{query}")
    assert r.status_code == 422 and r.json()["errors"]


def test_a_ticket_in_the_list(world):
    prio = f.priority("High")
    u = f.end_user()
    t = f.ticket("Needs paper", world["support"], staff_=world["ann"], user=u, prio=prio, isoverdue=True)
    row = next(r for r in login(world["ann"]).get("/api/v1/tickets").json()["results"] if r["id"] == t.pk)
    assert row["subject"] == "Needs paper" and row["status"]["state"] == "open"
    assert row["priority"]["name"] == "High" and row["department"]["name"] == "Support"
    assert row["assignee"] == {"id": world["ann"].pk, "name": "Ann Agent"}
    assert row["user"] == {"id": u.pk, "name": "Karen Customer", "email": "karen@example.org"}
    assert row["is_overdue"] is True and row["source"] == "web" and row["created"].endswith("Z")
    assert "passwd" not in str(row)


def test_a_ticket_with_nothing_attached_still_lists(world):
    bare = f.ticket("Bare", world["support"], status_=f.status("Open", "open"))
    row = next(r for r in login(world["ann"]).get("/api/v1/tickets").json()["results"] if r["id"] == bare.pk)
    assert row["assignee"] is None and row["team"] is None and row["user"] is None and row["priority"] is None


def test_ticket_detail_has_the_conversation_in_order(world):
    t = world["mine"]
    th = Thread.objects.create(object_id=t.pk, object_type=Thread.TICKET, created=f.NOW)
    for kind, who, body in (("M", "Karen", "Help"), ("N", "Ann", "internal"), ("R", "Ann", "Fixed")):
        ThreadEntry.objects.create(thread=th, type=kind, flags=0, poster=who, source="", body=body, format="html",
                                   ip_address="", created=f.NOW, updated=f.NOW)
    r = login(world["ann"]).get(f"/api/v1/tickets/{t.pk}")
    assert r.status_code == 200
    assert [e["type"] for e in r.json()["thread"]["entries"]] == ["message", "note", "response"]
    assert r.json()["thread"]["entries"][0]["body"] == "Help"


def test_a_ticket_the_agent_may_not_see_is_a_404_not_a_403(world):
    r = login(world["ann"]).get(f"/api/v1/tickets/{world['other'].pk}")
    assert r.status_code == 404 and r.json()["type"].endswith("/not-found")
    assert login(world["ann"]).get("/api/v1/tickets/999999").status_code == 404


def test_a_ticket_without_a_thread_has_empty_entries(world):
    r = login(world["ann"]).get(f"/api/v1/tickets/{world['mine'].pk}")
    assert r.json()["thread"] == {"id": None, "entries": []}
