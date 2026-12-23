import dns.exception
import dns.resolver
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from api import files
from api.mail import intake
from api.mail.domain import accepts_mail
from api.mail.parse import urgency_of
from osticket.models import (
    Attachment,
    CannedResponse,
    EmailTemplate,
    ThreadCollaborator,
    ThreadEntry,
    Ticket,
    TicketCdata,
    TicketPriority,
    UserEmail,
)
from tests import factories as f
from tests.test_filters_org_close import new_filter
from tests.test_mail import mailworld  # noqa: F401
from tests.test_mail_intake import desk, group, raw, setting  # noqa: F401

pytestmark = pytest.mark.django_db


def copied(ticket):
    rows = ThreadCollaborator.objects.filter(thread__object_id=ticket.pk, thread__object_type="T")
    return {UserEmail.objects.get(user_id=c.user_id).address: c.flags for c in rows}


def test_people_in_to_and_cc_join_the_ticket(desk):  # noqa: F811
    cc = "Sam Copy <sam@example.org>, support@example.com, dora@example.org"
    ticket = intake.process(raw(Cc=cc), desk["email_id"]).ticket
    assert copied(ticket) == {"sam@example.org": 3}


def test_copied_people_are_left_out_when_switched_off(desk):  # noqa: F811
    setting(add_email_collabs="0")
    ticket = intake.process(raw(Cc="sam@example.org"), desk["email_id"]).ticket
    assert copied(ticket) == {}


def test_an_agent_in_cc_is_added_inactive_when_agent_collaborators_are_off(desk):  # noqa: F811
    setting(disable_agent_collabs="1")
    ticket = intake.process(raw(Cc=desk["ann"].email), desk["email_id"]).ticket
    assert copied(ticket) == {desk["ann"].email: 2}


@pytest.mark.parametrize("headers, urgency", [
    ("X-Priority: 1 (Highest)", 2), ("Importance: high", 2), ("Priority: normal", 3), ("X-MSMail-Priority: Low", 4),
    ("Subject: priority", 0), ("", 0),
])
def test_priority_headers(headers, urgency):
    assert urgency_of(headers) == urgency


@pytest.mark.parametrize("switch, expected", [("1", True), ("0", False)])
def test_the_mails_priority_is_used_only_when_switched_on(desk, switch, expected):  # noqa: F811
    TicketPriority.objects.update(priority_urgency=9)
    urgent = f.priority("Emergency")
    urgent.priority_urgency = 2
    urgent.save()
    setting(use_email_priority=switch)
    ticket = intake.process(raw(X_Priority="1"), desk["email_id"]).ticket
    assert (TicketCdata.objects.get(ticket=ticket).priority == str(urgent.pk)) is expected


@pytest.fixture
def canned(desk):  # noqa: F811
    reply = CannedResponse.objects.create(dept=None, isenabled=1, title="Ack", response="We got it", lang="en_US",
                                          created=f.NOW, updated=f.NOW)
    stored = files.store("guide.txt", SimpleUploadedFile("guide.txt", b"read me").read(), "text/plain")
    Attachment.objects.create(object_id=reply.pk, type="C", file=stored, name=None, inline=0, lang=None)
    EmailTemplate.objects.create(tpl=group(), code_name="ticket.autoreply", subject="Got [#%{ticket.number}]",
                                 body="Dear %{recipient.name.first}, %{response}", created=f.NOW, updated=f.NOW)
    new_filter("Ack", [("subject", "contains", "toner")], [("canned", {"canned_id": reply.pk})], target="Email")
    return reply


def response_of(ticket):
    return ThreadEntry.objects.get(thread__object_id=ticket.pk, thread__object_type="T", type="R")


def test_a_filters_canned_reply_is_mailed_with_its_files(desk, canned):  # noqa: F811
    ticket = intake.process(raw(), desk["email_id"]).ticket
    entry = response_of(ticket)
    assert Attachment.objects.filter(type="H", object_id=entry.pk).count() == 1
    message, recipients, _ = next(m for m in desk["sent"] if m[0]["Subject"].startswith("Got "))
    assert recipients == ["dora@example.org"] and message["In-Reply-To"] == "<m1@client.test>"
    assert "We got it" in message.get_body(("plain",)).get_content()
    assert [a.get_filename() for a in message.iter_attachments()] == ["guide.txt"]


def test_an_automatic_mail_still_gets_the_canned_reply_in_the_thread_but_no_mail(desk, canned):  # noqa: F811
    ticket = intake.process(raw(Auto_Submitted="auto-generated"), desk["email_id"]).ticket
    assert response_of(ticket).poster == "SYSTEM (Canned Reply)"
    assert not [m for m in desk["sent"] if m[0]["Subject"].startswith("Got ")]
    assert Ticket.objects.get(pk=ticket.pk).isanswered in (False, 0)


@pytest.mark.parametrize("answers, expected", [
    ({"MX": "ok"}, True),
    ({"MX": dns.resolver.NoAnswer, "A": "ok"}, True),
    ({"MX": dns.resolver.NoAnswer, "A": dns.resolver.NoAnswer, "AAAA": dns.resolver.NoAnswer}, False),
    ({"MX": dns.resolver.NXDOMAIN}, False),
    ({"MX": dns.exception.Timeout}, True),
])
def test_address_check(monkeypatch, answers, expected):
    def resolve(name, record, **kwargs):
        if answers[record] != "ok":
            raise answers[record]()
        return []

    monkeypatch.setattr(dns.resolver, "resolve", resolve)
    setting(verify_email_addrs="1")
    assert accepts_mail("someone@example.org") is expected
    setting(verify_email_addrs="0")
    assert accepts_mail("someone@example.org") is True
