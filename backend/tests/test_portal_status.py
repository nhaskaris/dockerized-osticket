import pytest
from rest_framework.test import APIClient

from osticket.models import Issue, IssueSubscriber, IssueUpdate, Service
from tests import factories as f
from tests.test_portal_account import config

pytestmark = pytest.mark.django_db


def service(name, **kw):
    values = dict(description="", state="operational", sort=1, updated=f.NOW, check_type="", check_target="", check_expect="",
                  check_token="", check_auto=0, auto_state=0, check_fails=0, check_msg="")
    return Service.objects.create(name=name, **{**values, **kw})


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr("api.issues.send_mail", lambda to, subject, body: out.append((to, body)) or True)
    return out


def test_overview_and_issue_show_only_public_updates():
    service("Mail")
    issue = Issue.objects.create(title="Slow", description="d", severity="major", stage="investigating", staff=None,
                                 created=f.NOW, updated=f.NOW)
    for body, public in (("visible", 1), ("secret", 0)):
        IssueUpdate.objects.create(issue=issue, staff=None, body=body, is_public=public, created=f.NOW)
    c = APIClient()
    out = c.get("/api/v1/portal/status").json()
    assert out["overall"] == "degraded" and out["active"][0]["update"] == "visible" and len(out["health"]) == 90
    assert "secret" not in str(c.get("/api/v1/portal/status", {"id": issue.pk}).json())
    config(status_public="no")
    assert c.get("/api/v1/portal/status").status_code == 404


def test_subscribe_confirm_unsubscribe(sent):
    mail = service("Mail")
    c = APIClient()
    url = "/api/v1/portal/status/subscriptions"
    body = {"email": "Me@Example.com", "services": [mail.pk]}
    assert c.post(url, body, format="json").status_code == 202
    assert c.post(url, body, format="json").status_code == 202 and len(sent) == 1
    token = sent[0][1].split("t=")[1].split()[0]
    assert c.put(f"{url}/{token}").status_code == 204
    assert IssueSubscriber.objects.get().confirmed == 1 and IssueSubscriber.objects.get().email == "me@example.com"
    assert c.delete(f"{url}/{token}").status_code == 204 and c.delete(f"{url}/{token}").status_code == 404


def test_heartbeat():
    watched = service("Backup", check_type="heartbeat", check_token="a" * 32)
    c = APIClient(enforce_csrf_checks=True)
    assert c.post(f"/api/v1/portal/status/heartbeat/{'a' * 32}").status_code == 200
    assert c.get(f"/api/v1/portal/status/heartbeat/{'b' * 32}").status_code == 404
    watched.refresh_from_db()
    assert watched.last_beat is not None
