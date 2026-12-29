import pytest
from django.core.management import call_command

from api import audit, install
from api.external import schema
from osticket.models import ThreadEntry
from tests import factories as f
from tests.test_portal_account import person
from tests.test_portal_tickets import config, opened, signed

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("value", [None, "yes"])
def test_status_page_opens_whenever_the_menu_links_to_it(client, value):
    if value:
        config(status_public=value)
    assert client.get("/api/v1/portal/session").json()["nav"]["status"] is True
    assert client.get("/status.php").status_code != 404


def test_status_page_switched_off(client):
    config(status_public="no")
    assert client.get("/status.php").status_code == 404


def test_no_tables_are_made_before_the_install(monkeypatch):
    made = []
    monkeypatch.setattr(install, "tables", lambda: [])
    monkeypatch.setattr(audit, "create_table", lambda: made.append("audit"))
    monkeypatch.setattr(schema, "complete", lambda: made.append("schema"))
    call_command("ensure_tables")
    assert made == []


def test_thread_entries_carry_a_picture():
    mine, _ = person("a@example.com")
    ticket = opened(mine)
    ThreadEntry.objects.filter(type="R").update(staff=f.staff())
    config(client_avatar="local.ateam", agent_avatar="local.ateam")

    shown = signed("a@example.com").get(f"/api/v1/portal/tickets/{ticket.pk}").json()["thread"]

    pictures = [i["avatar"] for i in shown if i["kind"] == "entry"]
    assert len(pictures) == 2 and all("avatar.php?uid=" in p for p in pictures)
