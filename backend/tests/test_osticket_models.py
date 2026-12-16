"""How the osTicket models behave on data: the 0-means-none relations, the thread of a ticket, the composite keys."""

import pytest
from django.db import connection
from django.utils import timezone

from osticket.models import (
    Department,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    Role,
    Staff,
    StaffDeptAccess,
    Thread,
    ThreadEntry,
    Ticket,
    TicketCdata,
    TicketStatus,
    User,
)

pytestmark = pytest.mark.django_db
NOW = timezone.now()


def make_staff(username="agent", **kw):
    dept = kw.pop("dept", None)
    return Staff.objects.create(
        username=username, dept=dept, phone="", mobile="", signature="", isactive=True, isadmin=False,
        isvisible=True, onvacation=False, assigned_only=False, show_assigned_tickets=False, change_passwd=False,
        max_page_size=0, auto_refresh_rate=0, default_signature_type="none", default_paper_size="Letter",
        created=NOW, updated=NOW, **kw,
    )


def make_ticket(**kw):
    defaults = dict(flags=0, sort=0, ip_address="", source="Web", isoverdue=False, isanswered=False, email_id=0,
                    created=NOW, updated=NOW)
    defaults.update(kw)
    return Ticket.objects.create(**defaults)


def stored(table, column, pk_column, pk):
    with connection.cursor() as cur:
        cur.execute(f"SELECT {column} FROM {table} WHERE {pk_column} = %s", [pk])  # noqa: S608
        return cur.fetchone()[0]


def test_an_unassigned_ticket_stores_0_and_reads_none():
    t = make_ticket(number="100001")
    assert stored("ost_ticket", "staff_id", "ticket_id", t.pk) == 0  # what the PHP code expects
    t = Ticket.objects.get(pk=t.pk)
    assert t.staff is None and t.team is None and t.status is None and t.dept is None


def test_assigning_and_releasing_an_agent():
    agent = make_staff()
    t = make_ticket(number="100002", staff=agent)
    assert stored("ost_ticket", "staff_id", "ticket_id", t.pk) == agent.pk
    t.staff = None
    t.save()
    assert stored("ost_ticket", "staff_id", "ticket_id", t.pk) == 0
    assert Ticket.objects.get(pk=t.pk).staff is None


def test_select_related_keeps_tickets_whose_relations_are_0():
    agent = make_staff()
    dept = Department.objects.create(name="Support", tpl_id=0, sla=None, schedule_id=0, email_id=0,
                                     autoresp_email_id=0, manager=None, flags=0, signature="", ispublic=1,
                                     group_membership=0, ticket_auto_response=1, message_auto_response=1, path="",
                                     created=NOW, updated=NOW)
    open_ = TicketStatus.objects.create(name="Open", state="open", mode=3, flags=0, sort=1, properties="{}",
                                        created=NOW, updated=NOW)
    full = make_ticket(number="1", staff=agent, dept=dept, status=open_)
    bare = make_ticket(number="2")
    rows = {t.pk: t for t in Ticket.objects.select_related("staff", "dept", "status").order_by("pk")}
    assert set(rows) == {full.pk, bare.pk}, "an INNER JOIN would have dropped the ticket with no relations"
    assert rows[full.pk].staff.username == "agent" and rows[full.pk].status.name == "Open"
    assert rows[bare.pk].staff is None


def test_filtering_the_unassigned_uses_the_id_column():
    agent = make_staff()
    make_ticket(number="1", staff=agent)
    bare = make_ticket(number="2")
    assert list(Ticket.objects.filter(staff_id=0)) == [bare]


def test_the_thread_of_a_ticket_and_its_entries():
    t = make_ticket(number="3")
    other = make_ticket(number="4")
    th = Thread.objects.create(object_id=t.pk, object_type=Thread.TICKET, created=NOW)
    Thread.objects.create(object_id=other.pk, object_type=Thread.TASK, created=NOW)  # a task with the same id
    first = ThreadEntry.objects.create(thread=th, type=ThreadEntry.MESSAGE, flags=0, poster="Ann", source="Web",
                                       body="Hello", format="html", ip_address="", created=NOW, updated=NOW)
    reply = ThreadEntry.objects.create(thread=th, pid=first, type=ThreadEntry.RESPONSE, flags=0, poster="Bob",
                                       source="", body="Hi", format="html", ip_address="", created=NOW,
                                       updated=NOW)
    assert t.thread == th
    assert other.thread is None, "a task's thread is not the ticket's thread"
    assert [e.poster for e in th.entries.order_by("pk")] == ["Ann", "Bob"]
    assert ThreadEntry.objects.get(pk=first.pk).pid is None
    assert ThreadEntry.objects.get(pk=reply.pk).pid == first


def test_subject_comes_from_the_cdata_table():
    t = make_ticket(number="5")
    TicketCdata.objects.create(ticket=t, subject="Printer is on fire", priority="2")
    assert Ticket.objects.select_related("cdata").get(pk=t.pk).cdata.subject == "Printer is on fire"


def test_composite_keys():
    agent = make_staff()
    role = Role.objects.create(flags=1, name="All", created=NOW, updated=NOW)
    dept = Department.objects.create(name="IT", tpl_id=0, sla=None, schedule_id=0, email_id=0, autoresp_email_id=0,
                                     manager=None, flags=0, signature="", ispublic=1, group_membership=0,
                                     ticket_auto_response=1, message_auto_response=1, path="", created=NOW,
                                     updated=NOW)
    StaffDeptAccess.objects.create(staff=agent, dept=dept, role=role, flags=0)
    assert [a.dept.name for a in agent.dept_access.all()] == ["IT"]
    form = Form.objects.create(type="U", flags=0, title="t", name="n", created=NOW, updated=NOW)
    field = FormField.objects.create(form=form, type="text", label="L", name="l", sort=1, created=NOW,
                                     updated=NOW)
    entry = FormEntry.objects.create(form=form, object_id=1, object_type="U", sort=1, created=NOW, updated=NOW)
    FormEntryValue.objects.create(entry=entry, field=field, value="x")
    assert [v.value for v in entry.values.all()] == ["x"]


def test_a_user_with_no_organization_reads_none():
    u = User.objects.create(org=None, default_email=None, status=0, name="Ann", created=NOW, updated=NOW)
    assert stored("ost_user", "org_id", "id", u.pk) == 0
    assert User.objects.get(pk=u.pk).org is None


def test_a_row_pointing_at_nothing_survives_select_related():
    """osTicket has no foreign keys: an entry can point at a deleted thread, a queue column at staff 0."""
    th = Thread.objects.create(object_id=1, object_type="T", created=NOW)
    e = ThreadEntry.objects.create(thread=th, type="M", flags=0, poster="x", source="", body="b",
                                   format="html", ip_address="", created=NOW, updated=NOW)
    th.delete()  # the entry now points at a thread that does not exist
    assert [x.pk for x in ThreadEntry.objects.select_related("thread")] == [e.pk]
    assert ThreadEntry.objects.select_related("thread").get(pk=e.pk).thread is None
