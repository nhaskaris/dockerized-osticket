"""Tasks: class.task.php and the task routes of scp/app-api.php.

A task has its own conversation (thread object_type "A") and dynamic form (object_type "A"); it usually belongs to a
ticket (object_type "T"), which then gets a note when the task is closed or reopened."""

import html
import json

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from osticket.models import (
    Attachment,
    Department,
    Draft,
    Event,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    Staff,
    StaffDeptAccess,
    Task,
    TaskCdata,
    Team,
    Thread,
    ThreadEntry,
    ThreadEntryEmail,
    ThreadEvent,
    ThreadReferral,
    Ticket,
)

from . import actions, content_i18n, create, directory, field_files, fields, files, richtext, syslog
from .actions import core_config
from .i18n import N_
from .i18n.current import say, tr
from .permissions import _perms
from .problems import Problem
from .visibility import department_ids, team_ids

CREATE, EDIT, ASSIGN, TRANSFER = "task.create", "task.edit", "task.assign", "task.transfer"
REPLY, CLOSE, DELETE = "task.reply", "task.close", "task.delete"
ACTIONS = {"reply": REPLY, "close": CLOSE, "reopen": CREATE, "assign": ASSIGN, "edit": EDIT, "transfer": TRANSFER,
           "delete": DELETE}
OPEN, OVERDUE = 0x1, 0x2
OBJECT = "A"
DEPT_ACTIVE = 0x4
ORIGINAL_MESSAGE = 0x1


def is_open(task: Task) -> bool:
    return bool(task.flags & OPEN)


# ---- who may see and do what --------------------------------------------------------------------------------------

def visible_tasks(staff: Staff) -> Q:
    visible = Q(staff_id=staff.pk)
    if not staff.assigned_only and (depts := department_ids(staff)):
        visible |= Q(dept_id__in=depts)
    if teams := team_ids(staff):
        visible |= Q(team_id__in=teams)
    return visible


def roles(staff: Staff) -> dict[int, set[str]]:
    out = {staff.dept_id: _perms(staff.role)}
    for access in StaffDeptAccess.objects.filter(staff_id=staff.pk).select_related("role"):
        out[access.dept_id] = _perms(access.role)
    return out


def task_permissions(staff: Staff, task: Task) -> set[str]:
    """Task::checkStaffPerm(): the role in the task's department; being assigned gives access, not permissions."""
    return roles(staff).get(task.dept_id, set())


def has_anywhere(staff: Staff, permission: str) -> bool:
    return any(permission in perms for perms in roles(staff).values())


def require(task: Task, staff: Staff, permission: str) -> None:
    if permission not in task_permissions(staff, task):
        raise Problem(403, "forbidden", "Permission denied")


def can_payload(staff: Staff, task: Task) -> dict:
    allowed = task_permissions(staff, task)
    return {name: permission in allowed for name, permission in ACTIONS.items()}


def find(staff: Staff, task_id: int) -> Task:
    task = Task.objects.filter(visible_tasks(staff), pk=task_id).select_related("dept", "staff", "team").first()
    if task is None:
        raise Problem(404, "not-found", "No such task")
    return task


# ---- reading -------------------------------------------------------------------------------------------------------

def thread_of(task: Task) -> Thread:
    thread = Thread.objects.filter(object_id=task.pk, object_type=OBJECT).first()
    return thread or Thread.objects.create(object_id=task.pk, object_type=OBJECT, created=timezone.now())


def title_of(task: Task) -> str:
    return TaskCdata.objects.filter(task=task).values_list("title", flat=True).first() or ""


def ticket_of(task: Task) -> Ticket | None:
    if task.object_type != "T":
        return None
    return Ticket.objects.filter(pk=task.object_id).select_related("status", "dept", "user").first()


def assignee_name(task: Task) -> str | None:
    """Task::getAssigned(): the agent and, when there is one, the team."""
    names = []
    if task.staff_id and task.staff:
        names.append(actions._poster_name(task.staff))
    if task.team_id and task.team:
        names.append(content_i18n.team_name(task.team))
    return "/".join(names) or None


def is_assigned(task: Task) -> bool:
    return is_open(task) and bool(task.staff_id or task.team_id)


# ---- history -------------------------------------------------------------------------------------------------------

def log_event(task: Task, staff: Staff, state: str, data: dict | None = None, annul: str | None = None) -> None:
    thread = thread_of(task)
    event_id = Event.objects.filter(name=state).values_list("pk", flat=True).first()
    if event_id is None:
        return
    if annul and (annul_id := Event.objects.filter(name=annul).values_list("pk", flat=True).first()):
        ThreadEvent.objects.filter(thread=thread, event_id=annul_id).update(annulled=1)
    ThreadEvent.objects.create(
        thread=thread, thread_type=OBJECT, event_id=event_id, staff_id=task.staff_id or staff.pk or None,
        team_id=task.team_id or None, dept_id=task.dept_id or None, topic_id=None,
        data=json.dumps(data, separators=(",", ":")) if data else None,
        username=staff.username, uid=staff.pk, uid_type="S", annulled=0, timestamp=timezone.now())


def add_entry(task: Task, kind: str, body: str, title: str, staff: Staff, *, fmt: str = "html", ip: str = "",
              uploads: list | None = None) -> ThreadEntry:
    """One thread entry, stored as given (body already cleaned); no permission check and no alert."""
    thread = thread_of(task)
    now = timezone.now()
    pid = None
    if kind == ThreadEntry.RESPONSE:
        pid = ThreadEntry.objects.filter(thread=thread, type=ThreadEntry.MESSAGE).order_by("-pk").values_list("pk", flat=True).first()
    entry = ThreadEntry.objects.create(
        thread=thread, pid_id=pid, staff=staff if staff.pk else None, user=None, type=kind, flags=0,
        poster=actions._poster_name(staff), source="", title=title[:255], body=body or "-", format=fmt,
        ip_address=ip[:64], created=now, updated=now)
    if uploads:
        files.attach(entry.pk, uploads, files.shown_in(body, uploads))
    if kind == ThreadEntry.RESPONSE:
        thread.lastresponse = now
        thread.save()
    return entry


def _clean(text: str, fmt: str) -> str:
    if fmt == "html":
        cleaned = richtext.clean(text or "")
        return "" if richtext.is_blank(cleaned) else cleaned
    return actions.plain_body(text) if (text or "").strip() else ""


def send_alert(name: str, *args) -> None:
    def job():
        from .mail import task_alerts
        getattr(task_alerts, name)(*args)

    actions.after_commit(job)


def _touch(task: Task) -> None:
    task.updated = timezone.now()
    task.save()


@transaction.atomic
def post(task: Task, kind: str, text: str, title: str, status: str | None, staff: Staff, *, fmt: str = "text",
         uploads: list | None = None, ip: str = "") -> ThreadEntry:
    """Task::postReply() / postNote(), with the optional status change that comes with the entry."""
    if kind == "response":
        require(task, staff, REPLY)
    changes = bool(status) and (status == "closed") == is_open(task)
    if changes:
        require(task, staff, CLOSE if status == "closed" else CREATE)
    body = _clean(text, fmt)
    title = html.escape((title or "").strip(), quote=True)
    if not body and (kind == "response" or not title):
        message = "Response required" if kind == "response" else "Note content is required"
        raise Problem(422, "invalid", message, errors={"body": [message]})
    assignee = task.staff if task.staff_id else None
    entry = add_entry(task, ThreadEntry.RESPONSE if kind == "response" else ThreadEntry.NOTE, body, title, staff, fmt=fmt,
                      ip=ip, uploads=uploads)
    if changes:
        set_status(task, status, "", staff)
    _touch(task)
    Draft.objects.filter(namespace=f"task.{'response' if kind == 'response' else 'note'}.{task.pk}", staff_id=staff.pk).delete()
    send_alert("activity", task, staff, entry, N_("New Response") if kind == "response" else N_("New Internal Note"), assignee)
    return entry


# ---- status --------------------------------------------------------------------------------------------------------

def missing_required_fields(task: Task) -> list[FormField]:
    missing = []
    for entry in FormEntry.objects.filter(object_type=OBJECT, object_id=task.pk):
        values = {v.field_id: v.value for v in FormEntryValue.objects.filter(entry=entry)}
        for field in FormField.objects.filter(form=entry.form_id).order_by("sort", "pk"):
            if (field.flags or 0) & fields.CLOSE_REQUIRED and field.type != "thread" and not values.get(field.pk):
                missing.append(field)
    return missing


def _ticket_note(ticket: Ticket, task: Task, word: str, staff: Staff) -> None:
    now = timezone.now()
    note = ThreadEntry.objects.create(
        thread=actions.thread_of(ticket), pid_id=None, staff=staff, user=None, type=ThreadEntry.NOTE, flags=0,
        poster=actions._poster_name(staff), source="", title=f"Task {task.number} {word}", body=f"Task {word.lower()}",
        format="html", ip_address="", created=now, updated=now)
    ticket.updated = now
    ticket.save()
    actions.notify_staff("activity", ticket, staff, note, "New Internal Note")


@transaction.atomic
def set_status(task: Task, status: str, comments: str, staff: Staff) -> None:
    closing = status == "closed"
    if closing != is_open(task):
        raise Problem(422, "invalid", tr("The task is already closed") if closing else tr("The task is already open"))
    require(task, staff, CLOSE if closing else CREATE)
    now = timezone.now()
    if closing:
        if missing := missing_required_fields(task):
            names = ", ".join(f.label for f in missing)
            raise Problem(422, "cannot-close", say('This task is missing data on one or more required fields (%s) and cannot be closed', names))
        task.flags &= ~OPEN
        task.closed = now
    else:
        task.flags |= OPEN
        task.closed = None
    _touch(task)
    log_event(task, staff, "closed" if closing else "reopened", annul=None if closing else "closed")
    if ticket := ticket_of(task):
        if not closing and ticket.status.state == "closed" and (target := actions._reopen_status(ticket)):
            actions.set_status(ticket, target, staff, {actions.perm.CLOSE})
            ticket = ticket_of(task)
        _ticket_note(ticket, task, "Closed" if closing else "Reopened", staff)
    if comments.strip():
        title = f"Status changed to {'Completed' if closing else 'Open'}"
        post(task, "note", comments, title, None, staff)


# ---- assignment and transfer ---------------------------------------------------------------------------------------

def _assignee(kind: str, who_id: int):
    who = Staff.objects.filter(pk=who_id).first() if kind == "staff" else Team.objects.filter(pk=who_id).first()
    if who is None:
        raise Problem(422, "invalid", "Unknown assignee", errors={"assignee": ["Unknown assignee"]})
    return who


@transaction.atomic
def assign(task: Task, kind: str, who_id: int, staff: Staff, *, comments: str = "", claim: bool = False, alert: bool = True) -> None:
    require(task, staff, ASSIGN)
    who = _assignee(kind, who_id)
    if claim and is_assigned(task):
        raise Problem(422, "invalid", say('This task is currently assigned to %s', assignee_name(task)))
    current = task.staff_id if kind == "staff" else task.team_id
    if current == who.pk:
        message = tr("Task already assigned to the agent") if kind == "staff" else tr("Task already assigned to the team")
        raise Problem(422, "invalid", message, errors={"assignee": [message]})
    if not actions._dept_can_assign(task.dept, who):
        raise Problem(422, "cannot-assign", "Permission denied")
    if kind == "staff":
        task.staff = who
        data = {"claim": True} if who.pk == staff.pk else {"staff": [who.pk, actions._poster_name(who)]}
    else:
        task.team = who
        data = {"team": who.pk}
    _touch(task)
    log_event(task, staff, "assigned", data)
    note = None
    if comments.strip():
        name = actions._poster_name(who) if kind == "staff" else who.name
        note = add_entry(task, ThreadEntry.NOTE, actions.plain_body(comments), f"Task assigned to {name}", staff, fmt="text")
    if alert and not claim:
        send_alert("assignment", task, staff, who, note)


@transaction.atomic
def transfer(task: Task, dept_id: int, comments: str, staff: Staff, *, alert: bool = True) -> None:
    require(task, staff, TRANSFER)
    dept = Department.objects.filter(pk=dept_id).first()
    if dept is None or not dept.flags & DEPT_ACTIVE:
        raise Problem(422, "invalid", "Department selection is required", errors={"department": ["Department selection is required"]})
    if dept.pk == task.dept_id:
        raise Problem(422, "invalid", "Task already in the department", errors={"department": ["Task already in the department"]})
    old = task.dept
    task.dept = dept
    _touch(task)
    log_event(task, staff, "transferred", {"dept": dept.name})
    note = None
    if comments.strip():
        title = f"Task transferred from {old.name if old else ''} to {dept.name}"
        note = add_entry(task, ThreadEntry.NOTE, actions.plain_body(comments), title, staff, fmt="text")
    if alert:
        send_alert("transfer", task, staff, note)


@transaction.atomic
def delete(task: Task, comments: str, staff: Staff) -> None:
    require(task, staff, DELETE)
    thread = thread_of(task)
    log_event(task, staff, "deleted")
    entry_ids = list(ThreadEntry.objects.filter(thread=thread).values_list("pk", flat=True))
    Attachment.objects.filter(type="H", object_id__in=entry_ids).delete()
    ThreadEntryEmail.objects.filter(thread_entry_id__in=entry_ids).delete()
    ThreadEntry.objects.filter(thread=thread).delete()
    ThreadReferral.objects.filter(thread=thread).delete()
    ThreadEvent.objects.filter(thread=thread).update(thread=None)
    Thread.objects.filter(pk=thread.pk).delete()
    field_files.delete(FormEntry.objects.filter(object_type=OBJECT, object_id=task.pk))
    form_ids = list(FormEntry.objects.filter(object_type=OBJECT, object_id=task.pk).values_list("pk", flat=True))
    FormEntryValue.objects.filter(entry_id__in=form_ids).delete()
    FormEntry.objects.filter(pk__in=form_ids).delete()
    Draft.objects.filter(namespace__regex=rf"^task\..*\.{task.pk}$").delete()
    TaskCdata.objects.filter(task_id=task.pk).delete()
    number = task.number
    Task.objects.filter(pk=task.pk).delete()
    text = f"Task #{number} deleted by {actions._poster_name(staff)}"
    if comments.strip():
        text += f"<hr>{html.escape(comments.strip())}"
    syslog.write("Debug", f"Task #{number} deleted", text, alert=False)


# ---- creating ------------------------------------------------------------------------------------------------------

def new_number() -> str:
    seq_id = int(core_config("task_sequence_id", 0) or 0)
    fmt = core_config("task_number_format", "#") or "#"
    return create.next_number(seq_id, fmt, lambda number: Task.objects.filter(number=number).exists())


@transaction.atomic
def open_task(staff: Staff, *, ticket: Ticket | None, title: str, description: str, fmt: str, dept_id: int | None,
              due, assignee: tuple[str, int] | None, uploads: list, ip: str) -> Task:
    """Task::create(); the caller has checked the ticket is visible."""
    if not has_anywhere(staff, CREATE):
        raise Problem(403, "forbidden", "Permission denied")
    errors = {}
    title, body = title.strip(), _clean(description, fmt)
    if not title:
        errors["title"] = ["Title is required"]
    if not body:
        errors["description"] = ["Description is required"]
    dept = Department.objects.filter(pk=dept_id or (ticket.dept_id if ticket else 0)).first()
    if dept is None or not dept.flags & DEPT_ACTIVE:
        errors["department"] = ["Select an active department"]
    if due and due <= timezone.now():
        errors["duedate"] = ["Due date must be in the future"]
    who = _assignee(*assignee) if assignee else None
    if errors:
        raise Problem(422, "invalid", next(iter(errors.values()))[0], errors=errors)
    now = timezone.now()
    task = Task.objects.create(
        object_id=ticket.pk if ticket else 0, object_type="T" if ticket else "", number=new_number(), dept=dept,
        staff=None, team=None, lock=None, flags=OPEN, duedate=due, closed=None, created=now, updated=now)
    form = Form.objects.filter(type=OBJECT).order_by("pk").first()
    if form:
        entry = FormEntry.objects.create(form=form, object_id=task.pk, object_type=OBJECT, sort=1, created=now, updated=now)
        for field in FormField.objects.filter(form=form, name="title"):
            FormEntryValue.objects.create(entry=entry, field=field, value=title)
    TaskCdata.objects.create(task=task, title=title)
    first = add_entry(task, ThreadEntry.MESSAGE, body, "", staff, fmt=fmt, ip=ip, uploads=uploads)
    first.flags = ORIGINAL_MESSAGE
    first.save()
    log_event(task, staff, "created")
    if who and ASSIGN in task_permissions(staff, task):
        try:
            assign(task, assignee[0], who.pk, staff)
        except Problem:
            pass  # somebody who cannot take tasks in this department is skipped, as the PHP does
    send_alert("new_task", task, staff, first)
    return task


# ---- the form fields -----------------------------------------------------------------------------------------------

def _editable(field: FormField) -> bool:
    flags = field.flags or 0
    known = field.type in fields.KINDS or field.type == "files"
    return bool(flags & fields.AGENT_VIEW and flags & fields.AGENT_EDIT) and field.type != "thread" and known


def _form_entries(task: Task):
    for entry in FormEntry.objects.filter(object_type=OBJECT, object_id=task.pk).order_by("sort", "pk"):
        values = {v.field_id: v for v in FormEntryValue.objects.filter(entry=entry)}
        for field in FormField.objects.filter(form=entry.form_id).order_by("sort", "pk"):
            yield entry, field, values.get(field.pk)


def field_groups(task: Task) -> list[dict]:
    groups: dict[int, dict] = {}
    for entry, field, value in _form_entries(task):
        if _editable(field):
            info = field_files.with_urls(fields._custom(field, value, True), f"/api/v1/tasks/{task.pk}")
            groups.setdefault(entry.pk, {"title": content_i18n.form_title(entry.form), "fields": []})["fields"].append(info)
    return list(groups.values())


@transaction.atomic
def update_fields(task: Task, values: dict, note: str, staff: Staff) -> None:
    require(task, staff, EDIT)
    known = {str(f.pk): (e, f, v) for e, f, v in _form_entries(task) if _editable(f)}
    if unknown := [k for k in values if k not in known]:
        raise Problem(422, "invalid", "No such field", errors={k: ["No such field"] for k in unknown})
    changes = {}
    for key, value in values.items():
        entry, field, current = known[key]
        if field.type == "files":
            old = (current.value if current else None) or ""
            if directory.store_files(entry, field, value):
                new = FormEntryValue.objects.get(entry=entry, field=field).value
                changes[key] = [old, new]
            continue
        text, stored_id = fields.convert(field, value)
        old = current.value if current else None
        if (old or "") == text:
            continue
        if current:
            FormEntryValue.objects.filter(entry=entry, field=field).update(value=text, value_id=stored_id)
        else:
            FormEntryValue.objects.create(entry=entry, field=field, value=text, value_id=stored_id)
        if field.name == "title":
            if not text:
                raise Problem(422, "invalid", "Title is required", errors={key: ["Title is required"]})
            TaskCdata.objects.update_or_create(task=task, defaults={"title": text})
        changes[key] = [old, text]
    if note.strip():
        post(task, "note", note, "Task Updated", None, staff)
    if changes:
        log_event(task, staff, "edited", {"fields": changes})
    _touch(task)
