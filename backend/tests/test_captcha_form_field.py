"""The PHP Turnstile plugin leaves a required "turnstile" field on a form. It has no answer outside the public page, so
it must not stop a ticket from being opened by mail or by an agent."""

import pytest

from api import portal_fields
from api.create import USER_FORM_ID
from api.mail import intake
from osticket.models import Form, FormField, Ticket
from tests import factories as f
from tests.test_api_ticket_more import login, ticket_form, topic_setup, w  # noqa: F401
from tests.test_mail import mailworld  # noqa: F401
from tests.test_mail_intake import desk, raw  # noqa: F401

pytestmark = pytest.mark.django_db

REQUIRED_OF_EVERYONE = 30465  # the flags of the field on a live site: client and agent see, edit and must fill it


def add_captcha_fields():
    forms = set(Form.objects.filter(type__in=("T", "U")).values_list("pk", flat=True)) | {USER_FORM_ID}
    for form_id in forms:
        FormField.objects.create(form_id=form_id, type="turnstile", label="Verification", name="verify", configuration="",
                                 sort=9, flags=REQUIRED_OF_EVERYONE, created=f.NOW, updated=f.NOW)


def test_mail_from_a_new_sender_opens_a_ticket(desk):  # noqa: F811
    ticket_form(desk["t"])
    add_captcha_fields()
    assert intake.process(raw(), desk["email_id"]).kind == "ticket"


def test_an_agent_opens_a_ticket_for_a_new_person(w):  # noqa: F811
    topic = topic_setup(w)
    ticket_form(w["t1"])
    add_captcha_fields()
    w["ann"].permissions = '{"user.create": 1}'
    w["ann"].save()
    r = login(w["ann"]).post("/api/v1/tickets", {"name": "New Person", "email": "new@example.org", "topic": topic.pk,
                                                 "subject": "Toner", "text": "empty"}, format="json")
    assert r.status_code == 201, r.content
    assert Ticket.objects.filter(pk=r.json()["id"]).exists()


def test_the_public_forms_do_not_ask_for_it(desk):  # noqa: F811
    ticket_form(desk["t"])
    add_captcha_fields()
    for form in Form.objects.filter(type__in=("T", "U")):
        assert "turnstile" not in {field.type for field in portal_fields.shown(form.pk)}
