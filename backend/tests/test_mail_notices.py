import json
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command

from api import overdue
from api.mail import autoreply, intake, notices
from api.mail.render import render
from osticket.models import (
    Config,
    EmailTemplate,
    Event,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    HelpTopic,
    Sla,
    Syslog,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEvent,
    Ticket,
)
from tests import factories as f
from tests.test_mail import client, mailworld  # noqa: F401
from tests.test_mail_intake import desk, group, raw, setting  # noqa: F401

pytestmark = pytest.mark.django_db
PAST, FUTURE = f.NOW - timedelta(days=2), f.NOW + timedelta(days=2)


def template(code, subject, body):
    EmailTemplate.objects.create(tpl=group(), code_name=code, subject=subject, body=body, created=f.NOW, updated=f.NOW)


def plain(message) -> str:
    return message.get_body(("plain",)).get_content()


# ---- the overdue alert and its cron job -----------------------------------------------------------------------------

@pytest.fixture
def late(desk):  # noqa: F811
    w = desk
    Event.objects.get_or_create(name="overdue")
    template("ticket.overdue", "Stale Ticket Alert", "Hi %{recipient.name}, #%{ticket.number} is overdue. Signed %{ticket.dept.manager.name}")
    setting(overdue_alert_active="1", overdue_alert_assigned="1", overdue_alert_dept_members="1", overdue_alert_dept_manager="1")
    w["bob"] = f.staff("bob", w["support"], role=w["ann"].role, firstname="Bob", lastname="Agent")
    w["boss"] = f.staff("boss", w["support"], role=w["ann"].role, firstname="Mia", lastname="Manager")
    w["support"].manager = w["boss"]
    w["support"].save()
    w["t"].status = w["open"]
    w["t"].duedate = PAST
    w["t"].save()
    return w


def recipients(w):
    return sorted(r[0] for _, r, _ in w["sent"])


def test_a_ticket_past_its_due_date_is_flagged_and_the_assignee_and_manager_are_told(late):
    w = late
    w["t"].staff = w["bob"]
    w["t"].save()
    assert overdue.run() == 1
    t = Ticket.objects.get(pk=w["t"].pk)
    assert t.isoverdue
    assert ThreadEvent.objects.filter(thread=w["thread"], event__name="overdue").count() == 1
    assert recipients(late) == [w["bob"].email, w["boss"].email]
    message, _, envelope = w["sent"][0]
    assert message["Subject"] == "Stale Ticket Alert" and envelope == "support@example.com"
    assert "Signed Mia Manager" in plain(message)


def test_without_an_assignee_the_whole_department_is_told_once_each(late):
    w = late
    overdue.run()
    assert recipients(w) == sorted([w["ann"].email, w["bob"].email, w["boss"].email])


def test_only_the_manager_is_told_when_the_assignee_switch_is_off_for_an_assigned_ticket(late):
    w = late
    setting(overdue_alert_assigned="0")
    w["t"].staff = w["bob"]
    w["t"].save()
    overdue.run()
    assert recipients(w) == [w["boss"].email]


def test_a_second_run_flags_nothing_and_sends_nothing(late):
    w = late
    assert overdue.run() == 1
    w["sent"].clear()
    assert overdue.run() == 0 and w["sent"] == []
    assert ThreadEvent.objects.filter(event__name="overdue").count() == 1


def test_only_open_tickets_past_their_date_are_flagged(late):
    w = late
    future = f.ticket("Later", w["support"], status_=w["open"], duedate=FUTURE)
    closed = f.ticket("Done", w["support"], status_=f.status("Closed", "closed"), duedate=PAST)
    no_date = f.ticket("Undated", w["support"], status_=w["open"])
    sla_late = f.ticket("Sla late", w["support"], status_=w["open"], est_duedate=PAST)
    own_date_wins = f.ticket("Own date wins", w["support"], status_=w["open"], duedate=FUTURE, est_duedate=PAST)
    for t in (future, closed, no_date, sla_late, own_date_wins):
        Thread = type(w["thread"])
        Thread.objects.create(object_id=t.pk, object_type="T", created=f.NOW)
    assert overdue.run() == 2
    flagged = set(Ticket.objects.filter(isoverdue=True).values_list("pk", flat=True))
    assert flagged == {w["t"].pk, sla_late.pk}


def test_a_run_takes_at_most_a_hundred_tickets(late):
    w = late
    Thread = type(w["thread"])
    for _ in range(100):
        Thread.objects.create(object_id=f.ticket("x", w["support"], status_=w["open"], duedate=PAST).pk, object_type="T", created=f.NOW)
    assert overdue.run() == 100 and overdue.run() == 1


def test_an_sla_can_switch_the_alert_off_but_the_ticket_is_still_flagged(late):
    w = late
    sla = Sla.objects.create(schedule=None, flags=0x4, grace_period=1, name="Quiet", created=f.NOW, updated=f.NOW)
    w["t"].sla = sla
    w["t"].save()
    assert overdue.run() == 1 and w["sent"] == [] and Ticket.objects.get(pk=w["t"].pk).isoverdue


def test_no_alert_when_the_setting_is_off(late):
    setting(overdue_alert_active="0")
    assert overdue.run() == 1 and late["sent"] == []


def test_a_manager_flagging_a_ticket_by_hand_sends_the_same_alert(late):
    w = late
    w["t"].duedate = None
    w["t"].staff = w["bob"]
    w["t"].save()
    r = client(w["boss"]).patch(f"/api/v1/tickets/{w['t'].pk}", {"is_overdue": True}, format="json")
    assert r.status_code == 200, r.content
    assert recipients(w) == [w["bob"].email, w["boss"].email]


def test_the_command_runs_one_pass(late):
    out = StringIO()
    call_command("check_overdue", stdout=out)
    assert "flagged 1 tickets overdue" in out.getvalue()


# ---- notice to collaborators about a message ------------------------------------------------------------------------

@pytest.fixture
def circle(desk):  # noqa: F811
    w = desk
    template("ticket.activity.notice", "Re: %{ticket.subject} [#%{ticket.number}]",
             "Dear %{recipient.name.first}, %{poster.name} wrote: %{message} (%{recipient.ticket_link})")
    w["dora"] = f.end_user("Dora Collab", "dora@example.org")
    w["eve"] = f.end_user("Eve Collab", "eve@example.org")
    for user in (w["dora"], w["eve"]):
        ThreadCollaborator.objects.create(thread=w["thread"], user=user, flags=1, role="M", created=f.NOW, updated=f.NOW)
    return w


def message_from(w, user, **kw):
    return ThreadEntry.objects.create(thread=w["thread"], type="M", flags=0, user=user, poster=user.name, source="Web", body="New info",
                                      format="text", ip_address="", created=f.NOW, updated=f.NOW, **kw)


def test_a_collaborators_message_goes_to_the_owner_and_the_other_collaborators(circle):
    w = circle
    entry = message_from(w, w["dora"])
    assert notices.notify_collaborators(w["t"], entry)
    message, to, _ = w["sent"][0]
    assert to == ["karen@example.org", "eve@example.org"] and message["To"].endswith("<karen@example.org>")
    assert "eve@example.org" in message["Cc"] and "dora@" not in message["To"] + message["Cc"]
    assert message["Subject"] == f"Re: Printer is on fire [#{w['t'].number}]"
    assert "Dear Karen" in plain(message) and "Dora Collab wrote" in plain(message) and "New info" in plain(message)
    assert "Ref-Mid: " in plain(message)


def test_the_owners_message_goes_to_the_collaborators_who_are_greeted_as_such(circle):
    w = circle
    entry = message_from(w, w["t"].user)
    notices.notify_collaborators(w["t"], entry)
    message, to, _ = w["sent"][0]
    assert to == ["dora@example.org", "eve@example.org"] and "Cc" not in message
    assert "Dear Collaborator" in plain(message) and "Karen Customer wrote" in plain(message)


def test_the_owner_already_on_the_mail_is_not_greeted_by_name(circle):
    w = circle
    entry = message_from(w, w["dora"], recipients=json.dumps({"to": {"1": "Karen Customer <karen@example.org>"}}))
    notices.notify_collaborators(w["t"], entry)
    assert "Dear Collaborator" in plain(w["sent"][0][0])


def test_nobody_else_to_tell_means_no_mail(circle):
    w = circle
    ThreadCollaborator.objects.all().delete()
    assert notices.notify_collaborators(w["t"], message_from(w, w["t"].user)) is True
    assert w["sent"] == []


def test_an_inactive_collaborator_is_left_out(circle):
    w = circle
    ThreadCollaborator.objects.filter(user=w["eve"]).update(flags=0)
    notices.notify_collaborators(w["t"], message_from(w, w["dora"]))
    assert w["sent"][0][1] == ["karen@example.org"]


def test_the_notice_follows_the_setting_and_never_applies_to_mail(circle):
    w = circle
    entry = message_from(w, w["dora"])
    assert notices.collaborator_message_notice(w["t"], entry, "web") is False  # the setting is off
    setting(message_autoresponder_collabs="1")
    assert notices.collaborator_message_notice(w["t"], entry, "Email") is False and w["sent"] == []
    assert notices.collaborator_message_notice(w["t"], entry, "web", autorespond=False) is False
    assert notices.collaborator_message_notice(w["t"], entry, "web") is True and len(w["sent"]) == 1


def test_a_collaborators_reply_by_mail_does_not_trigger_a_second_notice(circle):
    w = circle
    setting(message_autoresponder_collabs="1")
    intake.process(raw("Dora Collab <dora@example.org>", f"Re: [#{w['t'].number}]", "me too", "<c1@client.test>"), w["email_id"])
    assert not [m for m, _, _ in w["sent"] if "wrote" in plain(m)]


# ---- the open tickets limit ----------------------------------------------------------------------------------------

@pytest.fixture
def limit(desk):  # noqa: F811
    w = desk
    template("ticket.overlimit", "Open Tickets Limit Reached", "Dear %{ticket.name.first}, log in at %{url}/tickets.php?e=%{ticket.email}")
    setting(max_open_tickets="2", overlimit_notice_active="1", admin_email="admin@example.org", alert_email_id=str(w["email_id"]))
    w["support"].ticket_auto_response = 1
    w["support"].save()
    w["t"].status = w["open"]
    w["t"].save()
    return w


def to_user(w):
    return [m for m, r, _ in w["sent"] if r == ["karen@example.org"]]


def test_reaching_the_limit_warns_the_requester_and_the_admin(limit):
    w = limit
    assert intake.process(raw("karen@example.org", "Second", "again", "<l1@client.test>"), w["email_id"]).kind == "ticket"
    notice = to_user(w)
    assert len(notice) == 1 and notice[0]["Subject"] == "Open Tickets Limit Reached" and notice[0]["Auto-Submitted"] == "auto-replied"
    assert "Dear Karen" in plain(notice[0]) and "http://help.test/tickets.php?e=karen@example.org" in plain(notice[0])
    admin = {m["Subject"]: plain(m) for m, r, _ in w["sent"] if r == ["admin@example.org"]}
    assert set(admin) == {"Maximum Open Tickets Limit (karen@example.org)", "Overlimit Notice"}
    assert "Open tickets: 2" in admin["Overlimit Notice"] and "Max allowed: 2" in admin["Overlimit Notice"]
    assert "Notice sent to the user." in admin["Overlimit Notice"]
    log = Syslog.objects.get()
    assert log.log_type == "Warning" and log.title == "Maximum Open Tickets Limit (karen@example.org)"
    assert log.log == "Maximum open tickets (2) reached for karen@example.org"


def test_below_the_limit_nothing_happens(limit):
    setting(max_open_tickets="3")
    intake.process(raw("karen@example.org", "Second", "again", "<l1@client.test>"), limit["email_id"])
    assert to_user(limit) == [] and not Syslog.objects.exists()


def test_without_the_notice_setting_only_the_log_and_the_first_admin_mail_remain(limit):
    w = limit
    setting(overlimit_notice_active="0")
    intake.process(raw("karen@example.org", "Second", "again", "<l1@client.test>"), w["email_id"])
    assert to_user(w) == []
    assert [m["Subject"] for m, r, _ in w["sent"] if r == ["admin@example.org"]] == ["Maximum Open Tickets Limit (karen@example.org)"]
    assert Syslog.objects.count() == 1


def test_a_machine_generated_mail_gets_no_notice_but_is_still_logged(limit):
    w = limit
    intake.process(raw("karen@example.org", "Away", "back soon", "<l2@client.test>", Auto_Submitted="auto-replied"), w["email_id"])
    assert to_user(w) == [] and Syslog.objects.count() == 1


def test_a_ticket_opened_by_an_agent_is_logged_but_the_requester_is_not_mailed(limit):
    w = limit
    second = f.ticket("By phone", w["support"], status_=w["open"], user=w["t"].user)
    autoreply.check_open_limit(second, w["t"].user, send_notice=False)
    assert to_user(w) == [] and Syslog.objects.count() == 1
    assert [r for _, r, _ in w["sent"]] == [["admin@example.org"]]


def test_a_refused_ticket_is_logged_without_mailing_the_admin(limit):
    w = limit
    f.ticket("Third", w["support"], status_=w["open"], user=w["t"].user)
    with pytest.raises(intake.Denied):
        intake.process(raw("karen@example.org", "Fourth", "no", "<l3@client.test>"), w["email_id"])
    log = Syslog.objects.get()
    assert log.title == "Ticket denied - karen@example.org" and log.log == "Max open tickets (2) reached for karen@example.org"
    assert w["sent"] == []


def test_the_log_level_decides_what_is_written(limit):
    setting(log_level="1")
    intake.process(raw("karen@example.org", "Second", "again", "<l1@client.test>"), limit["email_id"])
    assert not Syslog.objects.exists()
    assert Config.objects.get(key="log_level").value == "1"


def test_a_template_can_use_the_tickets_date_topic_priority_assignee_and_form_fields(late):
    w = late
    topic = HelpTopic.objects.create(topic="Network", flags=2, sort=1, ispublic=1, noautoresp=0, status_id=0, priority_id=0, dept_id=0, not_selectable=0, staff_id=0, team_id=0, sla_id=0, page_id=0, sequence_id=0, created=f.NOW, updated=f.NOW)
    form = Form.objects.create(type="G", flags=0, title="More", created=f.NOW, updated=f.NOW)
    room = FormField.objects.create(form=form, type="text", label="Room", name="Room", flags=0, sort=1, created=f.NOW, updated=f.NOW)
    entry = FormEntry.objects.create(form=form, object_id=w["t"].pk, object_type="T", sort=1, created=f.NOW, updated=f.NOW)
    FormEntryValue.objects.create(entry=entry, field=room, value="B12")
    w["t"].topic, w["t"].staff = topic, w["bob"]
    w["t"].save()
    Config.objects.update_or_create(namespace="core", key="default_timezone", defaults={"value": "Europe/Athens", "updated": f.NOW})
    ticket = Ticket.objects.get(pk=w["t"].pk)
    scope = notices.ticket_scope(ticket, ticket.user, w["bob"], "a@example.com", ticket.dept, None)
    text = render("%{ticket.create_date}|%{ticket.topic}|%{ticket.topic.name}|%{ticket.staff.name.first}|%{ticket.assigned}"
                  "|%{ticket.room}|%{ticket.dept.name}|%{ticket.close_date}|%{ticket.priority}", scope, is_html=False)
    created, *rest = text.split("|")
    assert str(ticket.created.year) in created
    assert rest == ["Network", "Network", "Bob", "Bob Agent", "B12", ticket.dept.name, "", ""]
