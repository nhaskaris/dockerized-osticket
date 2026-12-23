from api.content_i18n import tag
from api.exports import printable_body
from osticket.models import Translation
from tests import factories as f
from tests.test_mail import client
from tests.test_portal_account import config


def test_department_names_are_translated_on_screens_and_in_downloads(db):
    config(system_language="en_US", secondary_langs="el")
    dept = f.dept("Support")
    api = client(f.staff("boss", dept, isadmin=1, lang="el"))
    saved = api.put(f"/api/v1/content-translations/department/{dept.pk}", {"values": {f"dept.name.{dept.pk}": {"el": "Υποστήριξη"}}},
                    format="json")
    assert saved.status_code == 200, saved.content
    assert Translation.objects.get(object_hash=tag("dept.name", dept.pk)).text == "Υποστήριξη"

    export = api.get(f"/api/v1/departments/export?id={dept.pk}")
    assert "Όνομα" in export.content.decode()
    tickets = api.get("/api/v1/tickets/export?status=open")
    head = b"".join(tickets.streaming_content).decode()
    assert "Τμήμα" in head and "Department" not in head


def test_a_link_within_the_site_does_not_stop_a_printout(db):
    body = printable_body('<p><a href="/ticket/47">here</a> <a href="#x">there</a> <a href="https://e.org/a">out</a></p>', "H", 0)
    assert "/ticket/47" not in body and "#x" not in body and "https://e.org/a" in body
