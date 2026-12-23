"""Task alerts: Task::onNewTask(), onAssignment(), transfer() and onActivity()."""

import html
import logging
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from django.conf import settings

from osticket.models import Email, Staff, Task, Team, ThreadEntry

from .. import tasks
from . import language, smtp
from .alerts import TEAM_NO_ALERTS, alert_sender, available, dept_members, in_words, on, team_members
from .messageid import message_id
from .notices import (
    NameValue,
    Raw,
    company,
    config,
    dept_name,
    entry_html,
    full_name,
    sending_address,
    template_for,
)
from .render import render
from .text import html_to_text

log = logging.getLogger("api.alerts")
ADMIN_ONLY = 3  # Dept::ALERTS_ADMIN_ONLY


def _safely(what: str, task: Task, send) -> None:
    if not settings.OST_MAIL_ENABLED:
        return
    try:
        send()
    except Exception:  # a mail problem must never undo what was stored
        log.exception("%s of task %s not mailed", what, task.pk)


def scope(task: Task, actor: Staff, lang: str = "") -> dict:
    base = config("helpdesk_url").rstrip("/")
    dept = task.dept
    first = ThreadEntry.objects.filter(thread__object_id=task.pk, thread__object_type=tasks.OBJECT,
                                       type=ThreadEntry.MESSAGE).order_by("pk").first()
    return {
        "url": base,
        "company": company(),
        "staff": {"name": NameValue(full_name(actor)), "email": actor.email or "", "phone": actor.phone or ""},
        "task": {
            "id": task.pk, "number": task.number or "", "title": tasks.title_of(task),
            "description": entry_html(first) if first else Raw(""),
            "staff_link": f"{base}/scp/tasks.php?id={task.pk}",
            "dept": {"name": dept_name(dept, lang),
                     "manager": {"name": NameValue(full_name(dept.manager) if dept and dept.manager_id else "")}},
        },
    }


def _mail(task: Task, template, sender: Email, base: dict, name: str, address: str, staff_id: int,
          entry: ThreadEntry | None) -> None:
    values = {**base, "recipient": {"name": NameValue(name)}}
    body = render(template.body, values, is_html=True)
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = formataddr((name, address))
    message["Subject"] = " ".join(render(template.subject, values, is_html=False).split())
    message["Date"] = formatdate(localtime=False)
    mid = message_id(sender.email, utype="S", user_id=staff_id, entry_id=entry.pk if entry else 0,
                     thread_id=entry.thread_id if entry else 0)
    message["Message-ID"] = f"<{mid}>"
    message["X-Mailer"] = "osTicket Mailer"
    message.set_content(html_to_text(body))
    message.add_alternative(body, subtype="html")
    smtp.send(sender.pk, message, [address], sender.email)


def _deliver(task: Task, code: str, recipients: list, actor: Staff, sender: Email | None, extra: dict,
             entry: ThreadEntry | None, allowed=lambda s: True) -> set[str]:
    sent: set[str] = set()
    if not recipients:
        return sent
    template = template_for(task.dept, code)
    if sender is None or template is None:
        log.error("Alert %s of task %s not mailed: no address or template", code, task.pk)
        return sent
    written: dict[str, tuple] = {}
    for staff in recipients:
        if not available(staff) or not staff.email or staff.email in sent or not allowed(staff):
            continue
        lang = language.of_staff(staff)
        if lang not in written:
            written[lang] = (template_for(task.dept, code, lang) or template, {**scope(task, actor, lang), **in_words(extra, lang)})
        template_here, base = written[lang]
        _mail(task, template_here, sender, base, full_name(staff), staff.email, staff.pk, entry)
        sent.add(staff.email)
    return sent


def _can_access(task: Task, staff: Staff) -> bool:
    return Task.objects.filter(tasks.visible_tasks(staff), pk=task.pk).exists()


def new_task(task: Task, actor: Staff, description: ThreadEntry) -> None:
    def job():
        dept = task.dept
        if not on("task_alert_active") or dept is None or dept.group_membership == 2:
            return
        recipients = []
        if dept.group_membership != ADMIN_ONLY:
            if on("task_alert_dept_manager") and dept.manager_id:
                recipients.append(dept.manager)
            if on("task_alert_dept_members"):
                recipients += dept_members(dept)
        recipients = [s for s in recipients if s.pk != actor.pk and _can_access(task, s)]
        sender = alert_sender()
        sent = _deliver(task, "task.alert", recipients, actor, sender, {}, None)
        admin = config("admin_email")
        template = template_for(dept, "task.alert")
        if on("task_alert_admin") and admin and admin not in sent and sender and template:
            _mail(task, template, sender, scope(task, actor), "Admin", admin, 0, None)

    _safely("New task alert", task, job)


def assignment(task: Task, actor: Staff, who: Staff | Team, note: ThreadEntry | None) -> None:
    def job():
        if not on("task_assignment_alert_active"):
            return
        recipients = []
        if isinstance(who, Staff):
            if on("task_assignment_alert_staff"):
                recipients.append(who)
            name = full_name(who)
        else:
            name = who.name
            if who.flags & TEAM_NO_ALERTS == 0:
                if on("task_assignment_alert_team_members"):
                    recipients += team_members(who)
                elif on("task_assignment_alert_team_lead") and who.lead_id:
                    recipients.append(who.lead)
        extra = {"comments": entry_html(note) if note else Raw(""), "assignee": {"name": NameValue(name)},
                 "assigner": {"name": NameValue(full_name(actor))}}
        _deliver(task, "task.assignment.alert", recipients, actor, sending_address(task.dept), extra, note)

    _safely("Task assignment alert", task, job)


def transfer(task: Task, actor: Staff, note: ThreadEntry | None) -> None:
    def job():
        if not on("task_transfer_alert_active"):
            return
        dept = task.dept
        recipients = []
        assigned = tasks.is_assigned(task)
        if assigned and on("task_transfer_alert_assigned"):
            recipients += [task.staff] if task.staff_id else team_members(task.team)
        elif not assigned and on("task_transfer_alert_dept_members"):
            recipients += dept_members(dept)
        if on("task_transfer_alert_dept_manager") and dept.manager_id:
            recipients.append(dept.manager)
        _deliver(task, "task.transfer.alert", recipients, actor, sending_address(dept),
                 {"comments": entry_html(note) if note else Raw("")}, note)

    _safely("Task transfer alert", task, job)


def activity(task: Task, actor: Staff, entry: ThreadEntry, label: str, assignee: Staff | None) -> None:
    def job():
        if not on("task_activity_alert_active"):
            return
        dept = task.dept
        recipients = []
        if on("task_activity_alert_laststaff"):
            last = ThreadEntry.objects.filter(thread_id=entry.thread_id, type=ThreadEntry.RESPONSE,
                                              staff__isnull=False).exclude(staff_id=0).order_by("-pk").first()
            if last:
                recipients.append(last.staff)
        if on("task_activity_alert_assigned"):
            if assignee:
                recipients.append(assignee)
            elif tasks.is_open(task) and task.staff_id:
                recipients.append(task.staff)
            if task.team_id:
                recipients += team_members(task.team)
        if on("task_activity_alert_dept_manager") and dept and dept.manager_id:
            recipients.append(dept.manager)
        poster = entry.staff_id or actor.pk
        closed = not tasks.is_open(task)
        body = entry_html(entry)
        extra = {"note": {"poster": entry.poster, "title": html.unescape(entry.title or ""), "message": body},
                 "activity": {"title": label, "description": label}, "message": body,
                 "poster": {"name": NameValue(entry.poster)}}
        _deliver(task, "task.activity.alert", recipients, actor, alert_sender(), extra, entry,
                 allowed=lambda s: s.pk != poster and (not closed or _can_access(task, s)))

    _safely("Task activity alert", task, job)


def overdue(task: Task, actor: Staff) -> None:
    def job():
        dept = task.dept
        if not on("task_overdue_alert_active") or dept is None:
            return
        recipients = []
        assigned = tasks.is_assigned(task)
        if assigned and on("task_overdue_alert_assigned"):
            recipients += [task.staff] if task.staff_id else team_members(task.team)
        elif not assigned and on("task_overdue_alert_dept_members"):
            recipients += dept_members(dept)
        if on("task_overdue_alert_dept_manager") and dept.manager_id:
            recipients.append(dept.manager)
        _deliver(task, "task.overdue.alert", recipients, actor, sending_address(dept), {"comments": Raw("")}, None)

    _safely("Overdue task alert", task, job)
