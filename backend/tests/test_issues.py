from datetime import timedelta

import pytest
from django.utils import timezone

from api import issues
from osticket.models import Issue, IssueSubscriber, Service
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    support = f.dept("Support")
    return {"admin": login(f.staff("boss", support, isadmin=True)), "joe": login(f.staff("joe", support)),
            "ann": login(f.staff("ann", support))}


def add_service(w, name="Mail"):
    r = w["admin"].post("/api/v1/issues/services", {"name": name}, format="json")
    assert r.status_code == 201, r.content
    return r.json()["id"]


def test_an_issue_its_updates_and_who_may_change_them(w):
    service = add_service(w)
    post = lambda data: w["joe"].post("/api/v1/issues", data, format="json")  # noqa: E731
    assert "services" in post({"title": "Down"}).json()["errors"]
    r = post({"title": "Down", "services": [service], "description": "Looking"})
    assert r.status_code == 201, r.content
    pk = r.json()["id"]
    url = f"/api/v1/issues/{pk}"
    assert w["ann"].patch(url, {"title": "x"}, format="json").status_code == 403
    assert w["ann"].post(f"{url}/updates", {"stage": "resolved"}, format="json").status_code == 201
    out = w["joe"].get(url).json()
    assert out["stage"] == "resolved" and out["resolved"] and out["updates"][0]["body"] == "Status changed to Resolved"
    newest, first = out["updates"]
    assert w["joe"].delete(f"{url}/updates/{newest['id']}").status_code == 403
    assert w["joe"].patch(f"{url}/updates/{first['id']}", {"body": "Seen"}, format="json").status_code == 204
    assert w["ann"].delete(f"{url}/updates/{newest['id']}").status_code == 204
    assert Issue.objects.get(pk=pk).stage == "investigating" and Issue.objects.get(pk=pk).resolved is None
    assert w["joe"].delete(url).status_code == 403 and w["admin"].delete(url).status_code == 204
    assert w["joe"].patch("/api/v1/issues", {"public": False}, format="json").status_code == 403
    w["admin"].patch("/api/v1/issues", {"public": False}, format="json")
    assert w["admin"].get("/api/v1/issues").json()["public"] is False


def test_subscribers_are_mailed_once_per_address(w, monkeypatch, django_capture_on_commit_callbacks):
    mail, service = add_service(w), add_service(w, "Web")
    sent = []
    monkeypatch.setattr(issues, "send_mail", lambda to, subject, body: sent.append((to, subject)))
    for email, service_id, confirmed in (("all@x", None, 1), ("all@x", mail, 1), ("web@x", service, 1), ("no@x", None, 0)):
        IssueSubscriber.objects.create(email=email, issue_id=None, service_id=service_id, token="a" * 32,
                                       confirmed=confirmed, created=f.NOW)
    with django_capture_on_commit_callbacks(execute=True):
        w["joe"].post("/api/v1/issues", {"title": "Slow", "services": [mail]}, format="json")
    assert sent == [("all@x", "New issue: Slow")]


def test_services_order_checks_and_what_agents_see(w, monkeypatch):
    first, second = add_service(w, "A"), add_service(w, "B")
    patch = lambda who, pk, data: w[who].patch(f"/api/v1/issues/services/{pk}", data, format="json")  # noqa: E731
    assert patch("joe", first, {"state": "outage"}).status_code == 403
    assert "check.target" in patch("admin", first, {"check": {"type": "tcp", "target": "nohost"}}).json()["errors"]
    patch("admin", second, {"move": "up"})
    assert [s["name"] for s in w["joe"].get("/api/v1/issues/services").json()["results"]] == ["B", "A"]
    patch("admin", first, {"check": {"type": "tcp", "target": "db:5", "auto": True}})
    monkeypatch.setattr(issues, "probe", lambda service: (False, "refused"))
    assert patch("joe", first, {"run_check": True}).json()["state"] == "operational"
    out = patch("joe", first, {"run_check": True}).json()
    assert out["state"] == "outage" and out["check"]["down_by_check"] and out["check"]["target"] == ""
    monkeypatch.setattr(issues, "probe", lambda service: (True, "ok"))
    Service.objects.filter(pk=first).update(check_last=timezone.now() - timedelta(minutes=5))
    issues.run_due_checks()
    assert Service.objects.get(pk=first).state == "operational"
    assert w["admin"].delete(f"/api/v1/issues/services/{first}").status_code == 204
