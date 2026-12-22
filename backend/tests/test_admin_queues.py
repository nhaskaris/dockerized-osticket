import json

import pytest

from osticket.models import Queue, QueueColumn, QueueColumns, QueueSort
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    support = f.dept("Support")
    return {"support": support, "c": login(f.staff("boss", support, isadmin=True)), "agent": login(f.staff("joe", support))}


def make(w, **data):
    r = w["c"].post("/api/v1/queues", data, format="json")
    assert r.status_code == 201, r.content
    return r.json()["values"]


OPEN = [{"path": "status__state", "method": "includes", "value": ["open"]}]


def test_queue_and_subqueue(w):
    column = w["c"].put("/api/v1/queues/{}/columns/0".format(make(w, name="Seed", criteria=OPEN)["id"]),
                        {"name": "Ticket #", "primary": "number", "filter": "link:ticket"}, format="json")
    assert column.status_code == 200, column.content
    column = column.json()["values"]["id"]
    parent = make(w, name="Mine & yours", criteria=OPEN, columns=[{"id": column, "heading": "No"}],
                  exports=[{"path": "number"}])
    assert parent["name"] == "Mine & yours" and parent["columns"][0]["heading"] == "No"
    child = make(w, name="Late", parent_id=parent["id"], criteria=[{"path": "isoverdue", "method": "set", "value": None}], sort_id="::")
    row = Queue.objects.get(pk=child["id"])
    assert row.path == f"/{parent['id']}/{child['id']}/" and row.flags & 0xD8 == 0xD8
    r = w["c"].patch(f"/api/v1/queues/{parent['id']}", {"parent_id": child["id"]}, format="json")
    assert "parent_id" in r.json()["errors"]
    bulk = w["c"].post("/api/v1/queues/bulk", {"ids": [parent["id"]], "action": "delete"}, format="json").json()
    assert bulk["failed"]
    w["c"].post("/api/v1/queues/bulk", {"ids": [child["id"], parent["id"]], "action": "delete"}, format="json")
    assert not Queue.objects.filter(pk__in=[child["id"], parent["id"]]).exists() and not QueueColumns.objects.filter(queue_id=parent["id"]).exists()


def test_validation_and_kept_criteria(w):
    post = lambda data: w["c"].post("/api/v1/queues", data, format="json").json()["errors"]  # noqa: E731
    assert "criteria" in post({"name": "Empty"})
    assert "criteria.0" in post({"name": "x", "criteria": [{"path": "created", "method": "before", "value": "soon"}]})
    assert "criteria.0" in post({"name": "x", "criteria": [{"path": "nope", "method": "set"}]})
    assert "conditions.0" in post({"name": "x", "criteria": OPEN, "conditions": [
        {"path": "isoverdue", "method": "set", "styles": {"color": "red;x"}}]})
    queue = make(w, name="Old", criteria=OPEN)
    old = ["thread__lastresponse", "period", "td"]
    Queue.objects.filter(pk=queue["id"]).update(config=json.dumps({"criteria": [old], "conditions": []}))
    shown = w["c"].get(f"/api/v1/queues/{queue['id']}").json()["values"]["criteria"]
    assert shown[0]["supported"] is False
    r = w["c"].patch(f"/api/v1/queues/{queue['id']}", {"criteria": shown, "name": "Older"}, format="json")
    assert r.status_code == 200, r.content
    assert json.loads(Queue.objects.get(pk=queue["id"]).config)["criteria"] == [old]


def test_form_preview_sorts_and_admin_only(w):
    f.ticket(dept_=w["support"])
    form = w["c"].get("/api/v1/queues/form").json()
    assert form["values"]["criteria"][0]["path"] == "status__state"
    r = w["c"].post("/api/v1/queues/preview", {"criteria": OPEN}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["total"] == 1 and r.json()["head"] == ["Ticket", "Subject"]
    queue = make(w, name="Q", criteria=OPEN)
    r = w["c"].put(f"/api/v1/queues/{queue['id']}/sorts/0", {"name": "Newest", "rows": [{"path": "created", "desc": True}]},
                   format="json")
    assert r.status_code == 200 and QueueSort.objects.get(pk=r.json()["values"]["id"]).columns == '["-created"]'
    assert QueueColumn.objects.count() == 0
    assert w["agent"].get(f"/api/v1/queues/{queue['id']}").status_code == 403
    assert w["agent"].post("/api/v1/queues", {"name": "n", "criteria": OPEN}, format="json").status_code == 403
