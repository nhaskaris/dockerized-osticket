import json

import pytest

from osticket.models import (
    CannedResponse,
    Filter,
    FilterAction,
    FilterRule,
    FormEntry,
    FormEntryValue,
    FormField,
    Organization,
    Sla,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEvent,
    Ticket,
    User,
)
from tests import factories as f
from tests import test_api_ticket_more as more

pytestmark = pytest.mark.django_db
login, url, w, topic_setup, ticket_form = more.login, more.url, more.w, more.topic_setup, more.ticket_form


def new_filter(name, rules, actions, target="Web", **kw):
    from django.db.models import F

    from osticket.models import Department
    Department.objects.update(flags=F("flags").bitor(4))  # departments a filter may route to are active ones
    flt = Filter.objects.create(execorder=kw.pop("execorder", 1), isactive=1, flags=0, status=0, match_all_rules=kw.pop("all", 0),
                                stop_onmatch=kw.pop("stop", 0), target=target, email=None, name=name, created=f.NOW, updated=f.NOW)
    for what, how, val in rules:
        FilterRule.objects.create(filter=flt, what=what, how=how, val=val, isactive=1, notes="", created=f.NOW, updated=f.NOW)
    for i, (kind, cfg) in enumerate(actions):
        FilterAction.objects.create(filter=flt, sort=i, type=kind, configuration=json.dumps(cfg), updated=f.NOW)
    return flt


def post(c, w, t, **extra):
    body = {"user": w["karen"].pk, "topic": t.pk, "subject": "Toner is out", "text": "please send toner"}
    body.update(extra)
    return c.post("/api/v1/tickets", body, format="json")


def test_filter_routes_the_ticket_and_logs_what_it_changed(w):
    t = topic_setup(w)
    high = f.priority("High")
    plan = Sla.objects.create(schedule=None, flags=1, grace_period=2, name="Fast", created=f.NOW, updated=f.NOW)
    from osticket.models import Team
    team = Team.objects.create(flags=1, lead=None, name="Printers", notes="", created=f.NOW, updated=f.NOW)
    new_filter("Printers", [("subject", "contains", "TONER")],
               [("dept", {"dept_id": w["sales"].pk}), ("pri", {"priority": high.pk}), ("sla", {"sla_id": plan.pk}), ("team", {"team_id": team.pk})])
    new_filter("Never", [("subject", "equal", "nothing")], [("dept", {"dept_id": w["support"].pk})], execorder=2)
    new_filter("Email only", [("subject", "contains", "toner")], [("reject", {})], target="Email", execorder=3)
    r = post(login(w["ann"]), w, t)
    assert r.status_code == 201, r.content
    ticket = Ticket.objects.get(pk=r.json()["id"])
    assert ticket.dept_id == w["sales"].pk and ticket.sla_id == plan.pk and ticket.team_id == team.pk
    assert ticket.cdata.priority == str(high.pk)
    events = [json.loads(e.data) for e in ThreadEvent.objects.filter(event__name="edited", username="Ticket Filter")]
    assert {"value": "Sales", "filter": "Printers", "type": "Department"} in events
    assert {"value": "High", "filter": "Printers", "type": "Priority"} in events


def test_filter_reject_and_stop_and_match_all(w):
    t = topic_setup(w)
    c = login(w["ann"])
    new_filter("Spam", [("body", "match", "/free\\s+money/i")], [("reject", {})])
    assert post(c, w, t, text="Get FREE   money now").status_code == 403
    assert Ticket.objects.count() == 2
    assert post(c, w, t, text="honest question").status_code == 201
    new_filter("Both", [("subject", "starts", "Urgent"), ("body", "ends", "now")], [("dept", {"dept_id": w["sales"].pk})], all=1, stop=1, execorder=0)
    new_filter("Later", [("subject", "contains", "Urgent")], [("dept", {"dept_id": w["support"].pk})], execorder=5)
    r = post(c, w, t, subject="Urgent: help", text="fix it now")
    assert Ticket.objects.get(pk=r.json()["id"]).dept_id == w["sales"].pk  # the first filter stopped the second
    r = post(c, w, t, subject="Urgent: help", text="fix it later")  # only one of two rules matches
    assert Ticket.objects.get(pk=r.json()["id"]).dept_id == w["support"].pk


def test_banned_requester_cannot_get_a_ticket(w):
    t = topic_setup(w)
    from api import banlist
    banlist.add("karen@example.org")
    assert post(login(w["ann"]), w, t).status_code == 403


def test_filter_attaches_a_canned_reply_and_assigns_an_agent(w):
    t = topic_setup(w)
    canned = CannedResponse.objects.create(dept=None, isenabled=1, title="Ack", response="Hello %{ticket.name.first}, we got it",
                                           lang="en_US", created=f.NOW, updated=f.NOW)
    new_filter("Ack", [("subject", "contains", "toner")], [("canned", {"canned_id": canned.pk}), ("agent", {"staff_id": w["ann"].pk})])
    r = post(login(w["ann"]), w, t)
    ticket = Ticket.objects.get(pk=r.json()["id"])
    reply = ThreadEntry.objects.get(thread__object_id=ticket.pk, type="R")
    assert reply.poster == "SYSTEM (Canned Reply)" and "Hello Karen" in reply.body and not ticket.isanswered
    assert ticket.staff_id == w["ann"].pk


def test_organisation_collaborators_and_account_manager(w):
    t = topic_setup(w)
    org = Organization.objects.create(name="Acme", manager=f"s{w['ann'].pk}", status=1 | 4, domain="acme.test", extra=None,
                                      created=f.NOW, updated=f.NOW)
    colleague = f.end_user("Colin Colleague", "colin@acme.test")
    for u in (w["karen"], colleague):
        u.org = org
        u.save()
    r = post(login(w["ann"]), w, t)
    assert r.status_code == 201, r.content
    ticket = Ticket.objects.get(pk=r.json()["id"])
    assert [c.user_id for c in ThreadCollaborator.objects.all()] == [colleague.pk]  # the requester is not a collaborator
    assert ThreadEvent.objects.get(event__name="collab").data == json.dumps({"org": org.pk}, separators=(",", ":"))
    assert ticket.staff_id == w["ann"].pk
    org.status = 2
    org.save()
    colleague.status = 1  # primary contact
    colleague.save()
    other = f.end_user("Pam Other", "pam@acme.test")
    other.org = org
    other.save()
    ThreadCollaborator.objects.all().delete()
    post(login(w["ann"]), w, t)
    assert [c.user_id for c in ThreadCollaborator.objects.all()] == [colleague.pk]


def test_new_user_joins_the_organisation_of_their_domain(w):
    t = topic_setup(w)
    Organization.objects.create(name="Acme", manager="", status=0, domain="acme.test,.sub.test", extra=None, created=f.NOW, updated=f.NOW)
    w["ann"].permissions = '{"user.create": 1}'
    w["ann"].save()
    r = login(w["ann"]).post("/api/v1/tickets", {"name": "Zed", "email": "zed@x.sub.test", "topic": t.pk, "subject": "s", "text": "t"}, format="json")
    assert r.status_code == 201, r.content
    assert User.objects.get(name="Zed").org.name == "Acme"


def test_response_on_a_new_ticket_stores_recipients_and_marks_answered(w):
    t = topic_setup(w)
    ThreadCollaborator.objects.create(thread=more.with_thread(w["t1"]), user=w["bob"], flags=3, role="M", created=f.NOW, updated=f.NOW)
    r = post(login(w["ann"]), w, t, response="We are on it, thank you for waiting", notify=False)
    assert r.status_code == 201, r.content
    ticket = Ticket.objects.get(pk=r.json()["id"])
    reply = ThreadEntry.objects.get(thread__object_id=ticket.pk, type="R")
    assert reply.body == "We are on it, thank you for waiting" and ticket.isanswered and ticket.staff_id == w["ann"].pk
    assert reply.recipients is None  # "notify" was off: nobody was addressed
    r = post(login(w["ann"]), w, t, response="Second one, with mail", notify=True)
    reply = ThreadEntry.objects.filter(type="R").order_by("-pk").first()
    assert json.loads(reply.recipients) == {"to": {str(w["karen"].pk): "Karen Customer <karen@example.org>"}}
    assert reply.flags & 0x200 and not reply.flags & 0x100 and r.json()["mail"] == {"sent": False}


def test_reply_stores_who_it_was_addressed_to(w):
    from osticket.models import ThreadCollaborator as TC
    TC.objects.create(thread=w["th1"], user=w["bob"], flags=3, role="M", created=f.NOW, updated=f.NOW)
    c = login(w["ann"])
    c.post(url(w["t1"], "/entries"), {"type": "response", "body": "Hello there, all of you", "reply_to": "all"}, format="json")
    reply = ThreadEntry.objects.get(type="R")
    got = json.loads(reply.recipients)
    assert list(got["to"].values()) == ["Karen Customer <karen@example.org>"] and list(got["cc"].values()) == ["Bob Copy <bob@example.org>"]
    assert reply.flags & 0x100
    c.post(url(w["t1"], "/entries"), {"type": "response", "body": "Hello there, only you", "reply_to": "none"}, format="json")
    last = ThreadEntry.objects.filter(type="R").order_by("-pk").first()
    assert last.recipients is None and last.flags == 0


def test_required_on_close_fields_block_closing_until_filled(w):
    form = ticket_form(w["t1"])
    FormField.objects.filter(pk=form["room"].pk).update(flags=0x01000 | 0x02000 | 0x4 | 1)
    FormEntryValue.objects.filter(field=form["room"]).delete()
    w["closed"] = f.status("Closed", "closed")
    c = login(w["ann"])
    r = c.patch(url(w["t1"]), {"status": w["closed"].pk}, format="json")
    assert r.status_code == 409 or r.status_code == 422
    assert "Room" in r.json()["detail"] and "cannot be closed" in r.json()["detail"]
    assert "Room" in c.get(url(w["t1"])).json()["close_blocker"]
    # a help topic that switched the field off for this ticket lets it close
    FormEntry.objects.filter(pk=form["entry"].pk).update(extra=json.dumps({"disable": [form["room"].pk]}))
    assert c.patch(url(w["t1"]), {"status": w["closed"].pk}, format="json").status_code == 200


def test_required_on_close_filled_in_is_fine(w):
    form = ticket_form(w["t1"])
    FormField.objects.filter(pk=form["room"].pk).update(flags=0x01000 | 0x02000 | 0x4 | 1)
    closed = f.status("Closed", "closed")
    assert login(w["ann"]).patch(url(w["t1"]), {"status": closed.pk}, format="json").status_code == 200  # Room = "B12"


def test_referrals_make_tickets_visible_to_the_agent_team_or_department(w):
    from api.visibility import visible_tickets
    from osticket.models import Thread, ThreadReferral
    ticket = w["t1"]
    thread = more.with_thread(ticket)
    outsider = f.staff("zoe", f.dept("Elsewhere"), role=w["ann"].role)
    assert not Ticket.objects.filter(visible_tickets(outsider), pk=ticket.pk).exists()
    ref = ThreadReferral.objects.create(thread=thread, object_id=outsider.pk, object_type="S", created=f.NOW)
    assert Ticket.objects.filter(visible_tickets(outsider), pk=ticket.pk).exists()
    ref.delete()
    ThreadReferral.objects.create(thread=thread, object_id=outsider.dept_id, object_type="D", created=f.NOW)
    assert Ticket.objects.filter(visible_tickets(outsider), pk=ticket.pk).exists()
    outsider.assigned_only = True  # an agent limited to assigned tickets does not get the department's referrals
    assert not Ticket.objects.filter(visible_tickets(outsider), pk=ticket.pk).exists()
    # a merged child: the referral sits on the child thread
    ThreadReferral.objects.all().delete()
    Thread.objects.filter(pk=thread.pk).update(object_type="C")
    ThreadReferral.objects.create(thread=thread, object_id=outsider.pk, object_type="S", created=f.NOW)
    assert Ticket.objects.filter(visible_tickets(outsider), pk=ticket.pk).exists()


def test_assignment_comment_is_logged_as_a_note(w):
    c = login(w["ann"])
    r = c.patch(url(w["t1"]), {"assignee": {"staff": w["ann"].pk}, "comments": "<p>Taking this one</p>"}, format="json")
    assert r.status_code == 200, r.content
    note = ThreadEntry.objects.get(thread__object_id=w["t1"].pk, type="N")
    assert note.title == "Ticket claimed by " + " ".join(filter(None, [w["ann"].firstname, w["ann"].lastname])) and "Taking this one" in note.body
    c.patch(url(w["t1"]), {"assignee": {"staff": w["ann"].pk}, "comments": "<p> </p>"}, format="json")
    assert ThreadEntry.objects.filter(thread__object_id=w["t1"].pk, type="N").count() == 1


def test_new_ticket_note_becomes_the_assignment_comment(w):
    t = topic_setup(w)
    r = post(login(w["ann"]), w, t, assignee={"staff": w["ann"].pk}, note="Mine, please check")
    ticket = Ticket.objects.get(pk=r.json()["id"])
    notes = ThreadEntry.objects.filter(thread__object_id=ticket.pk, type="N")
    assert ticket.staff_id == w["ann"].pk and [n.title for n in notes] == ["Ticket claimed by " + " ".join(filter(None, [w["ann"].firstname, w["ann"].lastname]))]
    r = post(login(w["ann"]), w, t, note="Just a note")
    assert [n.title for n in ThreadEntry.objects.filter(thread__object_id=r.json()["id"], type="N")] == ["New Ticket"]
