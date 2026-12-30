"""What the React screens read."""

import pytest

from osticket.models import Event, Queue, QueueColumn, QueueColumns, QueueSort, QueueSorts
from tests import factories as f
from tests.test_api_ticket_more import ALL, login, role
from tests.test_portal_open import topic  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def w(topic):  # noqa: F811
    agent = f.staff("ann", topic.dept, role=role(ALL), isadmin=True)
    queue = Queue.objects.create(parent=None, flags=3, staff=None, sort=1, title="Open", config="[]", root="T", path="/",
                                 created=f.NOW, updated=f.NOW)
    for number, (name, path) in enumerate((("Ticket", "number"), ("Subject", "cdata__subject"), ("Created", "created"))):
        column = QueueColumn.objects.create(flags=0, name=name, primary=path)
        QueueColumns.objects.create(queue_id=queue.pk, column_id=column.pk, staff_id=None, bits=0, sort=number, width=100)
    sort = QueueSort.objects.create(root="T", name="Newest", columns='["-created"]')
    QueueSorts.objects.create(queue_id=queue.pk, queue_sort_id=sort.pk, bits=0, sort=1)
    Event.objects.get_or_create(name="created")
    client = login(agent)
    made = client.post("/api/v1/tickets", {"user": f.end_user().pk, "topic": topic.pk, "subject": "Printer", "text": "dry"},
                       format="json")
    assert made.status_code == 201, made.data
    return dict(c=client, queue=queue, sort=sort, ticket=made.data["id"], agent=agent)


def test_the_queue_table_has_the_queues_columns_and_sorts(w):
    out = w["c"].get(f"/api/v1/tickets/table?queue={w['queue'].pk}&sort=qs-{w['sort'].pk}").json()
    assert [c["heading"] for c in out["columns"]] == ["Ticket", "Subject", "Created"]
    row = out["rows"][0]
    assert row["cells"][1] == "Printer" and "T" in row["cells"][2] and row["threads"] == 1
    assert out["sorts"] == [{"id": f"qs-{w['sort'].pk}", "name": "Newest"}] and out["total"] == 1
    found = w["c"].get("/api/v1/tickets/table?q=Printer").json()
    assert found["queue"]["name"] == "Search: Printer" and found["total"] == 1


def test_a_ticket_page_has_its_event_lines(w):
    events = w["c"].get(f"/api/v1/tickets/{w['ticket']}").json()["thread"]["events"]
    assert events and "created this" in events[0]["html"]


def test_text_is_shown_once_escaped_and_a_field_reason_is_a_note(w):
    at = f"/api/v1/tickets/{w['ticket']}"
    sent = w["c"].post(f"{at}/entries", {"type": "note", "body": "a < b"}, format="json").json()["entry"]
    assert "a &lt; b" in sent["html"] and "&amp;" not in sent["html"]
    assert w["c"].patch(f"{at}/fields/source", {"value": "Web", "comments": "asked <b>on</b> the site"}, format="json").status_code == 200
    last = w["c"].get(at).json()["thread"]["entries"][-1]
    assert last["html"] == "<p>asked &lt;b&gt;on&lt;/b&gt; the site</p>"


def test_an_edit_line_says_what_changed(w):
    at = f"/api/v1/tickets/{w['ticket']}"
    Event.objects.get_or_create(name="edited")
    assert w["c"].patch(f"{at}/fields/source", {"value": "Web"}, format="json").status_code == 200
    line = " ".join(e["html"] for e in w["c"].get(at).json()["thread"]["events"])  # the fixture's dates set the order
    assert "edited this — Ticket Source: " in line and "<strong>Web</strong>" in line
