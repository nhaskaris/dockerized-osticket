import json

import pytest

from osticket.models import UserEmail
from tests import factories as f
from tests.test_mail import client

pytestmark = pytest.mark.django_db


@pytest.fixture
def two_departments():
    mine, theirs = f.dept("Support"), f.dept("Payroll")
    agent = f.staff("ann", mine)
    f.ticket("Printer here", mine, user=f.end_user("A", "a@example.org"))
    f.ticket("Printer there", theirs, user=f.end_user("B", "b@example.org"))
    return agent


def subjects(response):
    return sorted(row["subject"] for row in response.json()["results"])


def test_a_search_lists_every_ticket_only_with_the_permission(two_departments):
    agent = two_departments
    assert subjects(client(agent).get("/api/v1/tickets?q=Printer")) == ["Printer here"]
    agent.permissions = json.dumps({"search.all": 1})
    agent.save()
    assert subjects(client(agent).get("/api/v1/tickets?q=Printer")) == ["Printer here", "Printer there"]
    assert subjects(client(agent).get("/api/v1/tickets")) == ["Printer here"]


def test_the_tickets_of_one_user_or_organization(two_departments):
    agent = two_departments
    owner = UserEmail.objects.get(address="a@example.org").user
    rows = client(agent).get(f"/api/v1/tickets?user={owner.pk}")
    assert subjects(rows) == ["Printer here"]
    export = client(agent).get(f"/api/v1/tickets/export?user={owner.pk}")
    body = b"".join(export.streaming_content).decode()
    assert "Printer here" in body and "Printer there" not in body
    assert client(agent).get("/api/v1/tickets?org=abc").status_code == 422
