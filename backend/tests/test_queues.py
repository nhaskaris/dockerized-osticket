import json

import pytest
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from api import exports, queues
from api.admin_queues import stored
from osticket.models import (
    Department,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    Organization,
    Queue,
    QueueSort,
    StaffDeptAccess,
    Thread,
    ThreadEntry,
    Ticket,
    User,
)
from tests import factories as f
from tests.test_api_ticket_more import ALL, login, role
from tests.test_api_tickets import numbers

pytestmark = pytest.mark.django_db

PUBLIC, QUEUE, DISABLED, INHERIT = 1, 2, 4, 8


def queue(title, criteria, flags=PUBLIC | QUEUE, parent=None, staff=None, sort=1, **kw):
    now = timezone.now()
    q = Queue.objects.create(
        parent=parent, columns_id=None, default_sort=kw.pop("default_sort", None), flags=flags, staff=staff, sort=sort,
        title=title, config=json.dumps({"criteria": criteria, "conditions": []}), filter=None, root="T", path="",
        created=now, updated=now)
    q.path = f"/{q.pk}/"
    q.save()
    return q


@pytest.fixture(autouse=True)
def fresh_cache():
    cache.clear()


@pytest.fixture
def world():
    support, sales = f.dept("Support"), f.dept("Sales")
    ann, bob = f.staff("ann", support, role=role(ALL)), f.staff("bob", sales, role=role({}))
    open_, closed = f.status("Open", "open"), f.status("Closed", "closed")
    high, low = f.priority("High"), f.priority("Low")
    t = dict(
        plain=f.ticket("Printer", support, status_=open_, prio=low),
        mine=f.ticket("Mine", support, staff_=ann, status_=open_, prio=high),
        late=f.ticket("Late one", support, status_=open_, isoverdue=True, isanswered=True),
        done=f.ticket("Finished", support, status_=closed, closed=timezone.now()),
        elsewhere=f.ticket("Sales only", sales, status_=open_),
    )
    return dict(support=support, sales=sales, ann=ann, bob=bob, open=open_, closed=closed, high=high, low=low, **t)


def state(name, key):
    return ["status__state", "includes", {key: name}]


def test_the_tree_nests_children_hides_disabled_and_marks_private_searches(world):
    parent = queue("Open", [state("Open", "open")], sort=1)
    queue("Answered", [["isanswered", "set", None]], flags=QUEUE | INHERIT, parent=parent, sort=2)
    queue("Overdue", [["isoverdue", "set", None]], flags=QUEUE | INHERIT, parent=parent, sort=1)
    queue("Hidden", [], flags=PUBLIC | QUEUE | DISABLED, sort=2)
    queue("Mine &amp; urgent", [["isoverdue", "set", None]], flags=0, staff=world["ann"])
    c = login(world["ann"])
    body = c.get("/api/v1/queues").json()
    assert [q["name"] for q in body["queues"]] == ["Open"]
    assert [q["name"] for q in body["queues"][0]["children"]] == ["Overdue", "Answered"]
    assert body["saved"] == [{"id": Queue.objects.get(title="Mine &amp; urgent").pk, "name": "Mine & urgent"}]
    other = login(world["bob"]).get("/api/v1/queues").json()
    assert other["saved"] == []


def test_a_queue_lists_its_tickets_and_children_inherit_the_parents_criteria(world):
    parent = queue("Open", [state("Open", "open")])
    late = queue("Overdue", [["isoverdue", "set", None]], flags=QUEUE | INHERIT, parent=parent)
    c = login(world["ann"])
    assert numbers(c.get(f"/api/v1/tickets?queue={parent.pk}")) == {world[k].number for k in ("plain", "mine", "late")}
    assert numbers(c.get(f"/api/v1/tickets?queue={late.pk}")) == {world["late"].number}
    assert c.get("/api/v1/tickets?queue=999999").status_code == 404
    assert c.get("/api/v1/tickets?queue=abc").status_code == 422


def test_a_filter_stored_as_a_bare_list_is_applied_as_the_built_in_open_queue_is(world):
    parent = queue("Open", [state("Open", "open")])
    parent.config = json.dumps([state("Open", "open")])
    parent.save()
    c = login(world["ann"])
    assert world["done"].number not in numbers(c.get(f"/api/v1/tickets?queue={parent.pk}"))
    assert stored(parent)["criteria"] == [state("Open", "open")]


def test_assignee_queues_and_periods(world):
    team = f.team("Tier 2", members=[world["ann"]])
    world["plain"].team = team
    world["plain"].save()
    mine = queue("Mine", [["assignee", "includes", {"M": "Me", "T": "My teams"}]])
    not_me = queue("Teams", [["assignee", "!includes", {"M": "Me"}]], flags=QUEUE | INHERIT, parent=mine)
    today = queue("Closed today", [["closed", "period", "td"]])
    last_year = queue("Closed last year", [["closed", "period", "ly"]])
    c = login(world["ann"])
    assert numbers(c.get(f"/api/v1/tickets?queue={mine.pk}")) == {world["mine"].number, world["plain"].number}
    assert numbers(c.get(f"/api/v1/tickets?queue={not_me.pk}")) == {world["plain"].number}
    assert numbers(c.get(f"/api/v1/tickets?queue={today.pk}")) == {world["done"].number}
    assert numbers(c.get(f"/api/v1/tickets?queue={last_year.pk}")) == set()


def test_a_queue_hides_merged_children_but_not_linked_ones(world):
    parent = f.ticket("Parent", world["support"], status_=world["open"])
    merged = f.ticket("Merged child", world["support"], status_=world["open"], ticket_pid=parent)
    linked = f.ticket("Linked child", world["support"], status_=world["open"], ticket_pid=parent, flags=0x8)
    q = queue("Open", [state("Open", "open")])
    got = numbers(login(world["ann"]).get(f"/api/v1/tickets?queue={q.pk}"))
    assert parent.number in got and linked.number in got and merged.number not in got


def test_the_default_sort_of_the_queue_applies_unless_ordering_is_given(world):
    for prio, urgency in ((world["high"], 1), (world["low"], 4)):  # a smaller number is more urgent
        prio.priority_urgency = urgency
        prio.save()
    sort = QueueSort.objects.create(root="T", name="Priority", columns='["-cdata__priority","-created"]', updated=timezone.now())
    q = queue("Open", [state("Open", "open")], default_sort=sort)
    c = login(world["ann"])
    got = [t["number"] for t in c.get(f"/api/v1/tickets?queue={q.pk}").json()["results"]]
    assert got[:2] == [world["mine"].number, world["plain"].number]  # the high priority one first, then the low one
    by_number = [t["number"] for t in c.get(f"/api/v1/tickets?queue={q.pk}&ordering=number").json()["results"]]
    assert by_number == sorted(by_number)


def test_a_criterion_that_is_not_known_is_refused_not_guessed(world):
    q = queue("Odd", [["cdata__colour", "equal", "red"]])
    c = login(world["ann"])
    r = c.get(f"/api/v1/tickets?queue={q.pk}")
    assert r.status_code == 422 and "not supported" in json.dumps(r.json())
    assert c.get("/api/v1/queues/counts").json()["counts"][str(q.pk)] is None


def test_counts_cover_each_queue_and_respect_visibility(world):
    parent = queue("Open", [state("Open", "open")])
    late = queue("Overdue", [["isoverdue", "set", None]], flags=QUEUE | INHERIT, parent=parent)
    words = queue("Words", [[":keywords", None, "printer"]])
    closed = queue("Closed", [state("Closed", "closed")])
    counts = login(world["ann"]).get("/api/v1/queues/counts").json()["counts"]
    assert counts[str(parent.pk)] == 3 and counts[str(late.pk)] == 1 and counts[str(closed.pk)] == 1
    assert counts[str(words.pk)] is None  # osTicket shows keyword searches as "-" as well
    assert login(world["bob"]).get("/api/v1/queues/counts").json()["counts"][str(parent.pk)] == 1
    world["plain"].isoverdue = True
    world["plain"].save()
    cached = login(world["ann"]).get("/api/v1/queues/counts").json()["counts"]
    assert cached[str(late.pk)] == 1
    assert login(world["ann"]).get("/api/v1/queues/counts?fresh=1").json()["counts"][str(late.pk)] == 2


def test_search_options_list_what_the_dialog_offers(world):
    body = login(world["ann"]).get("/api/v1/tickets/search-options").json()
    assert {s["name"] for s in body["statuses"]} == {"Open", "Closed"}
    assert {d["name"] for d in body["departments"]} == {"Support", "Sales"}
    assert {a["name"] for a in body["agents"]} == {"Ann Agent"}.union({"Ann Agent"})
    assert "td" in {p["id"] for p in body["periods"]} and {s["id"] for s in body["sources"]} >= {"Web", "Email"}


def test_an_advanced_search_filters_and_can_be_saved_and_deleted(world):
    c = login(world["ann"])
    adv = {"state": "open", "priority": [world["high"].pk], "bogus": ["x"]}
    assert numbers(c.get("/api/v1/tickets", {"adv": json.dumps(adv)})) == {world["mine"].number}
    assert numbers(c.get("/api/v1/tickets", {"adv": json.dumps({"overdue": "set", "answered": "set"})})) == {world["late"].number}
    assert numbers(c.get("/api/v1/tickets", {"adv": json.dumps({"keywords": "printer"})})) == {world["plain"].number}
    assert c.get("/api/v1/tickets", {"adv": json.dumps({"bogus": [1]})}).status_code == 422
    assert c.get("/api/v1/tickets", {"adv": "not json"}).status_code == 422

    made = c.post("/api/v1/saved-searches", {"name": "High & open", "adv": adv}, format="json")
    assert made.status_code == 201, made.content
    saved = Queue.objects.get(pk=made.json()["id"])
    assert saved.title == "High &amp; open" and saved.staff_id == world["ann"].pk and saved.path == str(saved.pk)
    assert json.loads(saved.config)["criteria"] == [["status__state", "includes", {"open": "Open"}],
                                                    ["priority", "includes", {str(world["high"].pk): "High"}]]
    assert c.get("/api/v1/queues").json()["saved"] == [{"id": saved.pk, "name": "High & open"}]
    assert numbers(c.get(f"/api/v1/tickets?queue={saved.pk}")) == {world["mine"].number}
    assert c.post("/api/v1/saved-searches", {"name": "High & open", "adv": adv}, format="json").status_code == 422
    assert c.post("/api/v1/saved-searches", {"name": "Empty", "adv": {}}, format="json").status_code == 422
    assert c.post("/api/v1/saved-searches", {"adv": adv}, format="json").status_code == 422

    assert login(world["bob"]).delete(f"/api/v1/saved-searches/{saved.pk}").status_code == 404  # someone else's
    assert c.delete(f"/api/v1/saved-searches/{saved.pk}").status_code == 204
    assert not Queue.objects.filter(pk=saved.pk).exists()
    assert c.delete(f"/api/v1/saved-searches/{saved.pk}").status_code == 404


def test_a_public_queue_cannot_be_deleted_as_a_saved_search(world):
    q = queue("Open", [state("Open", "open")])
    assert login(world["ann"]).delete(f"/api/v1/saved-searches/{q.pk}").status_code == 404
    assert Queue.objects.filter(pk=q.pk).exists()


@pytest.mark.parametrize("code,start,end", [
    ("td", "2026-12-23", "2026-12-23"), ("yd", "2026-12-22", "2026-12-22"), ("tw", "2026-12-21", "2026-12-27"),
    ("lw", "2026-12-14", "2026-12-20"), ("tm", "2026-12-01", "2026-12-31"), ("lm", "2026-11-01", "2026-11-30"),
    ("tq", "2026-10-01", "2026-12-31"), ("lq", "2026-07-01", "2026-09-30"), ("ty", "2026-01-01", "2026-12-31"),
    ("ly", "2025-01-01", "2025-12-31")])
def test_period_boundaries(code, start, end):
    from datetime import date
    assert queues.period_bounds(code, date(2026, 12, 23)) == (date.fromisoformat(start), date.fromisoformat(end))  # a Wednesday


def test_last_week_on_a_monday_goes_back_to_the_monday_before_as_osticket_does():
    from datetime import date
    assert queues.period_bounds("lw", date(2026, 12, 21)) == (date(2026, 12, 7), date(2026, 12, 13))


def test_departments_users_and_the_directory(world):
    c = login(world["ann"])
    assert {d["name"] for d in c.get("/api/v1/departments").json()["results"]} == {"Support", "Sales"}
    karen = f.end_user("Karen Customer", "karen@example.org")
    f.end_user("Other Person", "other@example.net")
    assert c.get("/api/v1/users/lookup?q=k").json()["results"] == []  # too short
    assert c.get("/api/v1/users/lookup?q=KAR").json()["results"] == [{"id": karen.pk, "name": "Karen Customer", "email": "karen@example.org"}]
    assert [u["name"] for u in c.get("/api/v1/users/lookup?q=example.net").json()["results"]] == ["Other Person"]
    assert login(world["bob"]).get("/api/v1/users/lookup?q=karen").status_code == 403  # no right to create tickets

    body = c.get("/api/v1/directory/agents").json()
    assert [a["email"] for a in body["results"]] == ["ann@example.com"]  # Ann sees her own department's agents only
    assert {d["name"] for d in body["departments"]} == {"Support"}
    StaffDeptAccess.objects.create(staff=world["bob"], dept=world["support"], role=world["bob"].role, flags=0)
    body = c.get("/api/v1/directory/agents?sort=email&dir=desc").json()
    assert [a["email"] for a in body["results"]] == ["bob@example.com", "ann@example.com"]
    assert [a["email"] for a in c.get("/api/v1/directory/agents?q=bob").json()["results"]] == ["bob@example.com"]
    assert c.get("/api/v1/directory/agents?sort=nonsense").status_code == 422
    assert c.get("/api/v1/directory/agents?dept=abc").status_code == 422


def test_the_csv_export_uses_the_export_columns_of_the_queue(world):
    from osticket.models import QueueExport
    parent = queue("Open", [state("Open", "open")])
    child = queue("Overdue", [["isoverdue", "set", None]], flags=QUEUE | INHERIT | 0x80, parent=parent)
    for sort, (path, heading) in enumerate([("number", None), ("cdata__subject", "What"), ("cdata__colour", "Colour")]):
        QueueExport.objects.create(queue=parent, path=path, heading=heading, sort=sort)
    c = login(world["ann"])
    rows = c.get(f"/api/v1/tickets/export?queue={child.pk}")
    text = b"".join(rows.streaming_content).decode().lstrip("\ufeff").splitlines()
    assert text == ["Ticket Number,What,Colour", f"{world['late'].number},Late one,"]
    plain = queue("Closed", [state("Closed", "closed")])  # no export rows: the standard columns
    head = b"".join(c.get(f"/api/v1/tickets/export?queue={plain.pk}").streaming_content).decode().splitlines()[0]
    assert head.lstrip("\ufeff").startswith("Ticket Number,First Message,Date Created") and head.count(",") == 24


def test_text_date_custom_field_and_keyword_criteria(world):
    now = timezone.now()
    form = Form.objects.create(type="T", flags=0, title="Ticket", instructions="", name="", notes="",
                               created=now, updated=now)
    room = FormField.objects.create(form=form, flags=0, type="text", label="Room", name="room", configuration="",
                                    sort=1, hint="", created=now, updated=now)
    entry = FormEntry.objects.create(form=form, object_id=world["mine"].pk, object_type="T", sort=1, created=now, updated=now)
    FormEntryValue.objects.create(entry=entry, field=room, value="Lab 12", value_id=None)
    staff = world["ann"]

    def found(*criteria):
        q = queues.criteria_q(staff, list(criteria))
        return sorted(Ticket.objects.filter(q).values_list("cdata__subject", flat=True))

    assert found(["cdata__subject", "match", "/printer|finished/i"]) == ["Finished", "Printer"]
    assert found(["cdata__room", "contains", "lab"]) == ["Mine"]
    assert found([f"entries__answers!{room.pk}__value", "set", None]) == ["Mine"]
    assert found([":keywords", None, '"lab 12"']) == ["Mine"]
    assert found(["created", "ndaysago", {"until": 1, "int": "d"}], ["closed", "set", None]) == ["Finished"]
    assert found(["created", "before", "2000-01-01"]) == []
    rows = list(exports.csv_rows([world["mine"]], staff, ["number", "cdata__room"]))
    assert rows[0][1] == "Lab 12"
    with pytest.raises(queues.Unsupported):
        found(["cdata__subject", "match", "/(/"])


def test_filters_on_the_requester_the_conversation_and_merged_tickets(world):
    org = Organization.objects.create(name="Physics", domain="", extra=None, status=0, created=f.NOW, updated=f.NOW,
                                      manager="")
    eve = f.end_user("Eve Adams", "eve@example.org")
    User.objects.filter(pk=eve.pk).update(org=org)
    Ticket.objects.filter(pk=world["plain"].pk).update(user=eve, ip_address="10.0.0.7")
    Ticket.objects.filter(pk=world["mine"].pk).update(flags=0x8, ticket_pid=world["plain"].pk)
    Ticket.objects.filter(pk=world["late"].pk).update(flags=0x1)
    thread = Thread.objects.create(object_id=world["plain"].pk, object_type="T", created=f.NOW)
    for kind, flags in (("M", 0), ("R", 0), ("N", 0x4)):
        ThreadEntry.objects.create(thread=thread, type=kind, flags=flags, poster="x", source="", body="b", format="html",
                                   ip_address="", created=f.NOW, updated=f.NOW)

    def found(*criterion):
        q = queues.criterion_q(world["ann"], *criterion) & Q(pk__in=[world[k].pk for k in ("plain", "mine", "late")])
        return sorted(Ticket.objects.filter(q).values_list("pk", flat=True))

    plain, mine, late = (world[k].pk for k in ("plain", "mine", "late"))
    assert found("user__name", "contains", "adams") == [plain]
    assert found("user__emails__address", "equal", "EVE@example.org") == [plain]
    assert found("user__emails__address", "nequal", "eve@example.org") == [mine, late]
    assert found("user__org__name", "equal", "physics") == [plain]
    assert found("ip_address", "contains", "10.0") == [plain]
    assert found("linked", "set", None) == [mine] and found("merged", "set", None) == [late]
    assert found("thread_count", "equal", "2") == [plain] and found("thread_count", "less", "1") == [mine, late]
    assert found("task_count", "greater", "0") == [] and found("reopen_count", "equal", "0") == [plain, mine, late]
    assert found("collaborator_count", "equal", "0") and found("attachment_count", "equal", "0")
    assert Ticket.objects.filter(queues.regular_tickets(), pk=mine).exists()


def test_criteria_on_records_the_ticket_points_at():
    support = f.dept("Support")
    boss = f.staff("boss", support)
    Department.objects.filter(pk=support.pk).update(manager_id=boss.pk)
    t = f.ticket("Fan", support, user=f.end_user("Karen", "karen@example.org"))
    Organization.objects.create(name="Acme", manager="", status=0, domain="", created=f.NOW, updated=f.NOW)
    User.objects.filter(pk=t.user_id).update(org_id=Organization.objects.get(name="Acme").pk)

    def found(name, method, value):
        return t.pk in Ticket.objects.filter(queues.criterion_q(boss, name, method, value)).values_list("pk", flat=True)

    assert found("dept__name", "contains", "supp")
    assert not found("dept__name", "nequal", "Support")
    assert found("dept__manager", "includes", {f"s{boss.pk}": "Boss"})
    assert found("dept__manager__email", "equal", boss.email)
    assert found("user__org__name", "equal", "acme")
    assert not found("user__org__name", "nset", None)
    assert found("topic__topic", "nset", None)
    with pytest.raises(queues.Unsupported):
        found("dept__secret", "equal", "x")
