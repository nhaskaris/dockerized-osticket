import html
import logging
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from django.conf import settings
from django.db.models import Q

from osticket.models import (
    Department,
    Email,
    Organization,
    Staff,
    StaffDeptAccess,
    Team,
    TeamMember,
    ThreadEntry,
    Ticket,
    TicketCdata,
)

from ..visibility import visible_tickets
from . import language, smtp
from .messageid import message_id
from .notices import (
    NameValue,
    Raw,
    _safely,
    config,
    entry_html,
    full_name,
    sending_address,
    template_for,
    ticket_scope,
)
from .render import render
from .text import html_to_text

log = logging.getLogger("api.alerts")

ALERTS_DISABLED, ALERTS_DEPT_AND_EXTENDED = 2, 1
ACCESS_ALERTS, TEAM_NO_ALERTS, TEAM_MEMBER_ALERTS = 0x1, 0x2, 0x1
SLA_NO_ALERTS = 0x4  # Sla::FLAG_NOALERTS: "disable overdue alerts"


def on(key: str) -> bool:
    return config(key, "0") not in ("0", "")


def dept_members(dept: Department | None) -> list[Staff]:
    if dept is None or dept.group_membership == ALERTS_DISABLED:
        return []
    ids = set()
    if dept.group_membership == ALERTS_DEPT_AND_EXTENDED:
        ids = {a.staff_id for a in StaffDeptAccess.objects.filter(dept=dept) if a.flags & ACCESS_ALERTS}
    return list(Staff.objects.filter(Q(dept_id=dept.pk) | Q(pk__in=ids), isactive=True, onvacation=False))


def team_members(team: Team | None) -> list[Staff]:
    if team is None:
        return []
    rows = TeamMember.objects.filter(team=team).select_related("staff")
    return [m.staff for m in rows if m.flags & TEAM_MEMBER_ALERTS]


def available(staff) -> bool:
    return isinstance(staff, Staff) and bool(staff.isactive) and not staff.onvacation


def alert_sender() -> Email | None:
    for key in ("alert_email_id", "default_email_id"):
        if (found := Email.objects.filter(pk=int(config(key, "0") or 0)).first()):
            return found
    return None


def account_manager(ticket: Ticket) -> list[Staff]:
    owner = ticket.user
    org = Organization.objects.filter(pk=owner.org_id).first() if owner and owner.org_id else None
    if not org or not org.manager or not org.manager[1:].isdigit():
        return []
    code, who = org.manager[0], int(org.manager[1:])
    if code == "t":
        return team_members(Team.objects.filter(pk=who).first())
    return [s for s in [Staff.objects.filter(pk=who).first()] if s]


def last_respondent(ticket: Ticket) -> Staff | None:
    entry = (ThreadEntry.objects.filter(thread__object_id=ticket.pk, thread__object_type="T", type=ThreadEntry.RESPONSE,
                                        staff__isnull=False).exclude(staff_id=0).order_by("-pk").select_related("staff").first())
    return entry.staff if entry else None


def in_words(extra: dict, lang: str) -> dict:
    """The alert's own words, such as "New Response", in the reader's language."""
    label = extra.get("activity")
    if isinstance(label, str):
        return {**extra, "activity": language.word(lang, label)}
    if isinstance(label, dict):
        return {**extra, "activity": {key: language.word(lang, value) for key, value in label.items()}}
    return extra


def deliver(ticket: Ticket, code: str, recipients: list, actor: Staff, extra: dict, entry: ThreadEntry | None = None,
            skip: set | None = None, sender: Email | None = None) -> int:
    sender, template = sender or alert_sender(), template_for(ticket.dept, code)
    if sender is None or template is None:
        log.error("Alert %s of ticket %s not mailed: no alert address or template", code, ticket.pk)
        return 0
    owner = ticket.user
    owner_email = owner.default_email.address if owner and owner.default_email else ""
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    written: dict[str, tuple] = {}  # per language: the template and the values all its readers share
    sent = set(skip or ())
    count = 0
    for staff in recipients:
        if not available(staff) or not staff.email or staff.email in sent:
            continue
        lang = language.of_staff(staff)
        if lang not in written:
            written[lang] = (template_for(ticket.dept, code, lang) or template,
                             {**ticket_scope(ticket, owner, actor, owner_email, ticket.dept, cdata, lang), **in_words(extra, lang)})
        template_here, base = written[lang]
        scope = {**base, "recipient": {"name": NameValue(full_name(staff))}}
        body = render(template_here.body, scope, is_html=True)
        mid = message_id(sender.email, utype="S", user_id=staff.pk, entry_id=entry.pk if entry else 0,
                         thread_id=entry.thread_id if entry else 0)
        message = EmailMessage()
        message["From"] = formataddr((sender.name, sender.email))
        message["To"] = formataddr((full_name(staff), staff.email))
        message["Subject"] = " ".join(render(template_here.subject, scope, is_html=False).split())
        message["Date"] = formatdate(localtime=False)
        message["Message-ID"] = f"<{mid}>"
        message["X-Mailer"] = "osTicket Mailer"
        message.set_content(html_to_text(body))
        message.add_alternative(body, subtype="html")
        if smtp.send(sender.pk, message, [staff.email], sender.email):
            count += 1
        sent.add(staff.email)
    return count


def can_see(staff: Staff, ticket: Ticket) -> bool:
    return Ticket.objects.filter(visible_tickets(staff), pk=ticket.pk).exists()


def assignees_of(ticket: Ticket) -> list[Staff]:
    out = []
    if ticket.status.state == "open" and ticket.staff_id:
        out.append(ticket.staff)
    if ticket.team_id:
        out.extend(team_members(ticket.team))
    return out


def transfer(ticket: Ticket, actor: Staff, note: ThreadEntry | None) -> None:
    def job():
        dept = ticket.dept
        if not on("transfer_alert_active") or not dept_members(dept):
            return
        recipients = []
        assigned = bool(ticket.status.state == "open" and (ticket.staff_id or ticket.team_id))
        if assigned and on("transfer_alert_assigned"):
            recipients += [ticket.staff] if ticket.staff_id else team_members(ticket.team)
        elif on("transfer_alert_dept_members") and not assigned:
            recipients += dept_members(dept)
        if on("transfer_alert_dept_manager") and dept.manager_id:
            recipients.append(dept.manager)
        deliver(ticket, "transfer.alert", recipients, actor, {"comments": entry_html(note) if note else Raw("")}, note)

    _safely("Transfer alert", ticket, job)


def assignment(ticket: Ticket, actor: Staff, who, comments: ThreadEntry | None) -> None:
    def job():
        dept = ticket.dept
        if not on("assigned_alert_active") or not dept_members(dept):
            return
        recipients = []
        if isinstance(who, Staff):
            if on("assigned_alert_staff"):
                recipients.append(who)
            name = full_name(who)
        else:
            name = who.name
            if who.flags & TEAM_NO_ALERTS == 0:
                if on("assigned_alert_team_members"):
                    recipients += team_members(who)
                elif on("assigned_alert_team_lead") and who.lead_id:
                    recipients.append(who.lead)
        extra = {"comments": entry_html(comments) if comments else Raw(""), "assignee": {"name": NameValue(name)},
                 "assigner": {"name": NameValue(full_name(actor))}}
        deliver(ticket, "assigned.alert", recipients, actor, extra, comments)

    _safely("Assignment alert", ticket, job)


def activity(ticket: Ticket, actor: Staff, entry: ThreadEntry, label: str) -> None:
    def job():
        dept = ticket.dept
        if not on("note_alert_active") or not dept_members(dept):
            return
        recipients = []
        if on("note_alert_laststaff") and (last := last_respondent(ticket)):
            recipients.append(last)
        if on("note_alert_assigned"):
            recipients += assignees_of(ticket)
        if on("note_alert_dept_manager") and dept.manager_id:
            recipients.append(dept.manager)
        poster = entry.staff_id or actor.pk
        closed = ticket.status.state == "closed"
        allowed = [s for s in recipients if available(s) and s.pk != poster and (not closed or can_see(s, ticket))]
        body = entry_html(entry)
        extra = {"note": {"poster": entry.poster, "title": html.unescape(entry.title or ""), "message": body},
                 "activity": label, "comments": body}
        deliver(ticket, "note.alert", allowed, actor, extra, entry)

    _safely("Activity alert", ticket, job)


def new_ticket(ticket: Ticket, actor: Staff, message: ThreadEntry) -> None:
    def job():
        dept = ticket.dept
        if not on("ticket_alert_active") or dept is None:
            return
        assigned = bool(ticket.staff_id or ticket.team_id)
        manager = dept.manager if dept.manager_id else None
        recipients = []
        if dept_members(dept):
            if on("ticket_alert_dept_members") and not assigned:
                recipients += [m for m in dept_members(dept) if manager is None or m.pk != manager.pk]
            if on("ticket_alert_dept_manager") and manager:
                recipients.append(manager)
            if on("ticket_alert_acct_manager"):
                recipients += account_manager(ticket)
        extra = {"message": entry_html(message)}
        sender = alert_sender()
        sent = deliver(ticket, "ticket.alert", recipients, actor, extra, message)
        admin = config("admin_email")
        if (on("ticket_alert_admin") and admin and dept.group_membership != ALERTS_DISABLED and sender
                and admin not in {s.email for s in recipients if isinstance(s, Staff)}):
            stand_in = Staff(pk=0, firstname="Admin", lastname="", email=admin, isactive=True, onvacation=False)
            deliver(ticket, "ticket.alert", [stand_in], actor, extra, message)
        return sent

    _safely("New ticket alert", ticket, job)


def new_message(ticket: Ticket, actor: Staff, message: ThreadEntry) -> None:
    def job():
        dept = ticket.dept
        if not on("message_alert_active") or not dept_members(dept):
            return
        recipients = []
        if on("message_alert_laststaff") and (last := last_respondent(ticket)):
            recipients.append(last)
        if on("message_alert_assigned"):
            if ticket.staff_id:
                recipients.append(ticket.staff)
            elif ticket.team_id:
                recipients += team_members(ticket.team)
        if on("message_alert_dept_manager") and dept.manager_id:
            recipients.append(dept.manager)
        if on("message_alert_acct_manager"):
            recipients += account_manager(ticket)
        extra = {"message": entry_html(message), "poster": {"name": NameValue(message.poster or "")}}
        deliver(ticket, "message.alert", recipients, actor, extra, message)

    _safely("New message alert", ticket, job)


def overdue(ticket: Ticket, actor: Staff, comments: str = "") -> None:
    """Ticket::onOverdue(): the "Stale Ticket Alert" to the assignee (or the department when nobody has the ticket) and
    the manager. Sent from the department's address, not the alert address; an SLA can switch it off."""
    def job():
        sla, dept = ticket.sla, ticket.dept
        if (sla is not None and sla.flags & SLA_NO_ALERTS) or not on("overdue_alert_active") or not dept_members(dept):
            return
        recipients = []
        if (ticket.staff_id or ticket.team_id) and on("overdue_alert_assigned"):
            recipients += [ticket.staff] if ticket.staff_id else team_members(ticket.team)
        elif on("overdue_alert_dept_members") and not (ticket.staff_id or ticket.team_id):
            recipients += dept_members(dept)
        if on("overdue_alert_dept_manager") and dept.manager_id:
            recipients.append(dept.manager)
        deliver(ticket, "ticket.overdue", recipients, actor, {"comments": Raw(comments)}, sender=sending_address(dept))

    _safely("Overdue alert", ticket, job)


def alert_admin(subject: str, text: str) -> bool:
    """osTicket::alertAdmin(): a plain-text mail to the admin address from the alert address."""
    admin, sender = config("admin_email"), alert_sender()
    if not admin or sender is None or not settings.OST_MAIL_ENABLED:
        return False
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = admin
    message["Subject"] = " ".join(subject.split())
    message["Date"] = formatdate(localtime=False)
    message["X-Mailer"] = "osTicket Mailer"
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(f"{text}\n\n{config('helpdesk_url')}")
    try:
        return smtp.send(sender.pk, message, [admin], sender.email)
    except Exception:  # noqa: BLE001 - an alert must never break what triggered it
        log.exception("Could not mail the admin alert %r", subject)
        return False
