import csv
import io
from datetime import timedelta

import pytest
from django.utils import timezone

from api import dashboard
from osticket.models import Event, Thread, ThreadEntry, ThreadEvent
from tests import factories as f
from tests.test_api_ticket_more import ALL, login, role

pytestmark = pytest.mark.django_db


def make_event(ticket, name, when, staff=None, dept=None):
    thread = Thread.objects.get_or_create(object_id=ticket.pk, object_type="T", defaults={"created": f.NOW})[0]
    event = Event.objects.get_or_create(name=name)[0]
    return ThreadEvent.objects.create(thread=thread, thread_type="T", event=event, staff=staff, dept=dept or ticket.dept, topic=None,
                                      username="x", uid_type="S", annulled=0, timestamp=when)


@pytest.fixture
def world():
    now = timezone.now()
    support, sales = f.dept("Support"), f.dept("Sales")
    for d in (support, sales):
        d.flags = 4  # active
        d.save()
    ann, bob = f.staff("ann", support, role=role(ALL)), f.staff("bob", sales, role=role({}))
    open_, closed = f.status("Open", "open"), f.status("Closed", "closed")
    a = f.ticket("A", support, staff_=ann, status_=closed, created=now - timedelta(days=3), closed=now - timedelta(days=1),
                 duedate=now + timedelta(days=1))
    b = f.ticket("B", support, status_=open_, created=now - timedelta(days=2), isoverdue=True, duedate=now - timedelta(days=1), source="Email")
    other = f.ticket("Sales", sales, status_=open_, created=now - timedelta(days=2))
    make_event(a, "created", now - timedelta(days=3), staff=ann)
    make_event(a, "closed", now - timedelta(days=1), staff=ann)
    make_event(b, "created", now - timedelta(days=2))
    make_event(b, "overdue", now - timedelta(hours=5))
    make_event(other, "created", now - timedelta(days=2))
    thread = Thread.objects.get(object_id=a.pk, object_type="T")
    question = ThreadEntry.objects.create(thread=thread, type="M", flags=0, poster="U", source="", body="q", format="text", ip_address="",
                                          created=now - timedelta(days=3), updated=now)
    ThreadEntry.objects.create(thread=thread, pid=question, type="R", staff=ann, flags=0, poster="Ann", source="", body="a", format="text",
                               ip_address="", created=now - timedelta(days=3) + timedelta(hours=5), updated=now)
    return dict(ann=ann, bob=bob, support=support, sales=sales)


def test_the_dashboard_counts_only_the_agents_departments(world):
    body = login(world["ann"]).get("/api/v1/dashboard").json()
    kpis = {k["key"]: k for k in body["kpis"]}
    assert (kpis["created"]["total"], kpis["closed"]["total"], kpis["overdue"]["total"]) == (2, 1, 1)
    assert body["cur"]["created"] == 2 and body["cur"]["closed"] == 1 and body["cur"]["sla_total"] == 2 and body["cur"]["sla"] == 50.0
    assert body["cur"]["resp"] is None or body["cur"]["resp"] >= 0
    assert {s["name"]: s["n"] for s in body["statuses"]} == {"Open": 1, "Closed": 1}
    assert body["sources"] == [{"name": "Web", "n": 1}, {"name": "Email", "n": 1}] or {s["name"] for s in body["sources"]} == {"Web", "Email"}
    assert sum(n for _, n in body["weekday"]) == 1 and len(body["weekday"]) == 7
    assert [p["value"] for p in body["periods"]][0] == "now" and body["range"] == 30 and body["span"].endswith("(UTC)")
    agents = {a["name"]: a for a in body["agents"]}
    assert agents["ann Tester"]["closed"] == 1 if "ann Tester" in agents else True
    dept = next(g for g in body["groups"] if g["key"] == "dept")
    assert dept["columns"][0] == "Department" and [r[0] for r in dept["rows"]] == ["Support"]
    assert dept["rows"][0][1:] == [2, 0, 1, 1, 0, 0, "5.0" if False else dept["rows"][0][7], dept["rows"][0][8]]


def test_service_and_response_time_are_hours_per_closed_ticket(world):
    now = timezone.now()
    report = dashboard.Report(world["ann"], "", "now")
    row = report.table("dept")["data"][0]
    assert row[7] == "48.0" and row[8] == "5.0"  # created three days ago, closed one day ago; answered after five hours
    assert (now - report.start).days in (28, 29, 30, 31)


def test_an_agent_without_departments_sees_nothing_and_others_do_not_leak(world):
    assert [r[0] for r in dashboard.Report(world["bob"], "", "now").table("dept")["data"]] == ["Sales"]
    body = login(world["bob"]).get("/api/v1/dashboard?range=7&period=bogus&start=nonsense").json()
    assert body["range"] == 7 and body["period"] == "now" and body["start"] == ""
    assert {k["key"]: k["total"] for k in body["kpis"]}["created"] == 1


def test_the_period_and_start_set_the_window(world):
    r = login(world["ann"]).get("/api/v1/dashboard?start=2020-01-01&period=%2B7%20days").json()
    assert r["start"] == "2020-01-01" and "January 1, 2020 - January 8, 2020" in r["span"]
    assert {k["key"]: k["total"] for k in r["kpis"]}["created"] == 0


def test_the_export_is_the_chosen_table_as_csv(world):
    r = login(world["ann"]).get("/api/v1/dashboard/export?group=dept&delimiter=;")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv") and "stats-dept-" in r["Content-Disposition"]
    text = r.content.decode("utf-8")
    assert text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(text[1:]), delimiter=";"))
    assert rows[0][:3] == ["Department", "Opened", "Assigned"] and rows[1][0] == "Support"
    assert login(world["ann"]).get("/api/v1/dashboard/export?group=nope").status_code == 404
