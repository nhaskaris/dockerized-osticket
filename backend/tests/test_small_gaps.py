import pytest
from rest_framework.test import APIClient

from api import admin_queues, portal_sso, queues
from api.admin_forms import setting_value
from api.problems import Problem
from osticket.models import Form, FormEntry, FormEntryValue, FormField, Ticket, User, UserAccount
from tests import factories as f
from tests.test_portal_account import config, person
from tests.test_portal_tickets import opened, signed

pytestmark = pytest.mark.django_db


def test_file_type_groups_are_stored_by_name():
    types = {"image": "Images", "audio": "Audio and Music"}
    assert setting_value("mimetypes", "multi", types, ["image"]) == {"image": "Images"}
    with pytest.raises(Problem):
        setting_value("mimetypes", "multi", types, ["exe"])


def test_queues_filter_on_date_fields():
    form = Form.objects.create(type="T", title="T", instructions="", notes="", flags=0, created=f.NOW, updated=f.NOW)
    field = FormField.objects.create(form=form, flags=1, type="datetime", label="Due", name="visit", configuration="", sort=1,
                                     hint="", created=f.NOW, updated=f.NOW)
    tickets = {}
    for value in ("2026-12-01", "2026-12-02 09:30:00 EET", "2026-12-05 00:00:00 EET", ""):
        ticket = f.ticket()
        entry = FormEntry.objects.create(form=form, object_id=ticket.pk, object_type="T", sort=1, created=f.NOW, updated=f.NOW)
        FormEntryValue.objects.create(entry=entry, field=field, value=value)
        tickets[value[:10]] = ticket.pk

    def found(method, value=None):
        ids = set(Ticket.objects.filter(queues.criterion_q(None, "cdata__visit", method, value)).values_list("pk", flat=True))
        return sorted(day for day, pk in tickets.items() if pk in ids)

    assert found("equal", "2026-12-02") == ["2026-12-02"]
    assert found("before", "2026-12-02") == ["2026-12-01"]
    assert found("after", "2026-12-02") == ["2026-12-02", "2026-12-05"]
    assert found("between", {"left": "2026-12-01", "right": "2026-12-02"}) == ["2026-12-01", "2026-12-02"]
    assert found("nequal", "2026-12-02") == ["2026-12-01", "2026-12-05"]
    assert found("nset") == [""]
    offered = admin_queues.searchable(f.staff("searcher", dept_=f.dept()))
    assert "period" in [m["id"] for m in offered["cdata__visit"]["methods"]]


def test_keyword_results_are_ranked():
    user, _ = person("a@example.com")
    body_only = opened(user, subject="Other")
    subject = opened(user, subject="question about printers")
    ranked = Ticket.objects.order_by(queues.keyword_rank("question").desc(), "pk")
    assert [t.pk for t in ranked] == [subject.pk, body_only.pk]
    listed = signed("a@example.com").get("/api/v1/portal/tickets", {"keywords": "question"}).json()
    assert listed["sort"] == "relevance" and listed["results"][0]["id"] == subject.pk


def test_the_requester_prints_a_ticket_without_notes():
    user, _ = person("a@example.com")
    ticket = opened(user)
    c = signed("a@example.com")
    out = c.get(f"/api/v1/portal/tickets/{ticket.pk}/print", {"psize": "A4"})
    assert out.status_code == 200 and out.content.startswith(b"%PDF")
    assert APIClient().get(f"/api/v1/portal/tickets/{ticket.pk}/print").status_code == 401


def test_single_sign_on_finds_or_registers():
    config(client_registration="public")
    user, account = person("a@example.com")
    values = {"attr_username": "email", "attr_email": "email"}
    assert portal_sso.account_of_claims(values, {"email": "a@example.com"}).pk == account.pk
    made = portal_sso.account_of_claims(values, {"email": "new@example.com", "given_name": "New", "family_name": "Person"})
    assert made.status == 1 and made.user.name == "New Person"
    assert portal_sso.account_of_claims(values, {"email": "x@example.com", "email_verified": False}) is None
    assert portal_sso.account_of_claims({**values, "verify_email": "0"}, {"email": "x@example.com", "email_verified": False})
    config(client_registration="disabled")
    assert portal_sso.account_of_claims(values, {"email": "y@example.com"}) is None
    assert User.objects.count() == 3 and UserAccount.objects.count() == 3


def test_sso_without_providers():
    c = APIClient()
    assert c.get("/api/v1/portal/sessions/config").json()["external"] == []
    assert c.get("/api/v1/portal/auth/1/start").status_code == 404
    assert portal_sso.listed() == []
