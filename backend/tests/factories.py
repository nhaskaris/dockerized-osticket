"""Rows for the tests, with every NOT NULL column osTicket's tables have filled in."""

import bcrypt
from django.utils import timezone

from osticket.models import (
    Department,
    Staff,
    Team,
    TeamMember,
    Ticket,
    TicketCdata,
    TicketPriority,
    TicketStatus,
    User,
    UserEmail,
)

NOW = timezone.now()
PASSWORD = "correct horse battery"


def php_hash(password: str = PASSWORD, prefix: bytes = b"$2a$") -> str:
    """What osTicket stores: bcrypt with a $2a$ (or $2y$) prefix, cost 8."""
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=4)).replace(b"$2b$", prefix).decode()


def dept(name="Support", path=None, manager=None, pid=None):
    d = Department.objects.create(
        name=name, tpl=None, sla=None, schedule=None, email=None, autoresp_email=None, manager=manager, pid=pid,
        flags=0, signature="", ispublic=1, group_membership=0, ticket_auto_response=1, message_auto_response=1,
        path="", created=NOW, updated=NOW)
    d.path = path or f"/{d.pk}/"
    d.save()
    return d


def staff(username="agent", dept_=None, password=PASSWORD, **kw):
    defaults = dict(
        username=username, dept=dept_, phone="", mobile="", signature="", isactive=True, isadmin=False,
        isvisible=True, onvacation=False, assigned_only=False, show_assigned_tickets=False, change_passwd=False,
        max_page_size=0, auto_refresh_rate=0, default_signature_type="none", default_paper_size="Letter",
        passwd=php_hash(password), firstname="Ann", lastname="Agent", email=f"{username}@example.com",
        created=NOW, updated=NOW)
    defaults.update(kw)
    return Staff.objects.create(**defaults)


def status(name="Open", state="open"):
    return TicketStatus.objects.get_or_create(
        name=name, defaults=dict(state=state, mode=3, flags=0, sort=1, properties="{}", created=NOW, updated=NOW))[0]


def priority(name="High"):
    return TicketPriority.objects.get_or_create(
        priority=name.lower(), defaults=dict(priority_desc=name, priority_color="#fff", priority_urgency=2, ispublic=1))[0]


def end_user(name="Karen Customer", email="karen@example.org"):
    u = User.objects.create(org=None, default_email=None, status=0, name=name, created=NOW, updated=NOW)
    e = UserEmail.objects.create(user=u, flags=0, address=email)
    u.default_email = e
    u.save()
    return u


_n = [100000]


def ticket(subject="Printer is on fire", dept_=None, staff_=None, team=None, status_=None, user=None, prio=None, **kw):
    _n[0] += 1
    defaults = dict(
        number=str(_n[0]), flags=0, sort=0, ip_address="", source="Web", isoverdue=False, isanswered=False,
        created=NOW, updated=NOW, dept=dept_, staff=staff_, team=team, status=status_ or status(), user=user)
    defaults.update(kw)
    t = Ticket.objects.create(**defaults)
    TicketCdata.objects.create(ticket=t, subject=subject, priority=str(prio.pk) if prio else "")
    return t


def team(name="Night shift", members=()):
    t = Team.objects.create(lead=None, flags=1, name=name, notes="", created=NOW, updated=NOW)
    for m in members:
        TeamMember.objects.create(team=t, staff=m, flags=0)
    return t
