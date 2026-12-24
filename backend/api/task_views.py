import csv
import io
from datetime import UTC, datetime
from urllib.parse import quote

from django.db.models import Exists, F, OuterRef, Q
from django.db.models.functions import Length
from django.http import HttpResponse
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import (
    Attachment,
    Department,
    Staff,
    Task,
    TaskCdata,
    Team,
    Thread,
    ThreadEntry,
    Ticket,
    TicketCdata,
)

from . import content_i18n, exports, files, from_entry, tasks
from .clientip import client_ip
from .entries import shown
from .i18n import N_
from .i18n.current import say, tr
from .problems import Problem
from .thread_tools import EditInput, edit_source, rewrite
from .ticket_views import MAX_BULK, AssigneeField, visible_ticket
from .views import Pagination, attachments_of, entry_payload, person, screen_extras

ORDERING = {"created": ("created",), "updated": ("updated",), "due": ("duedate",), "closed": ("closed",),
            "number": (Length("number"), "number"), "title": ("cdata__title",), "department": ("dept__name",)}
QUEUES = ("open", "assigned", "overdue", "closed")
MAX_EXPORT = 10000


def _who(assignee: dict | None) -> tuple[str, int] | None:
    return next(iter(assignee.items())) if assignee else None


def _flagged(qs, bit: int):
    return qs.alias(**{f"bit{bit}": F("flags").bitand(bit)}).filter(**{f"bit{bit}__gt": 0})


def _queue(qs, staff, queue: str):
    if queue == "closed":
        return qs.alias(open_bit=F("flags").bitand(tasks.OPEN)).filter(open_bit=0)
    qs = _flagged(qs, tasks.OPEN)
    if queue == "assigned":
        return qs.filter(staff_id=staff.pk)
    return _flagged(qs, tasks.OVERDUE) if queue == "overdue" else qs


def base(staff):
    return Task.objects.filter(tasks.visible_tasks(staff)).select_related("dept", "staff", "team", "cdata")


def listed(staff, params):
    """-> (queryset in order, the queue that applies)."""
    qs, queue = base(staff), params.get("queue") or "open"
    if queue not in QUEUES:
        raise serializers.ValidationError({"queue": [say('Use one of: %s.', ', '.join(QUEUES))]})
    if q := (params.get("q") or "").strip():
        titled = Exists(TaskCdata.objects.filter(task_id=OuterRef("pk"), title__icontains=q))
        qs, queue = qs.filter(Q(number__startswith=q) | Q(titled)), ""  # a search looks in every queue
    else:
        qs = _queue(qs, staff, queue)
    ordering = params.get("ordering", "-created")
    fields = ORDERING.get(ordering.lstrip("-"))
    if fields is None:
        raise serializers.ValidationError({"ordering": [say('Use one of: %s, with - for descending.', ', '.join(sorted(ORDERING)))]})
    descending = ordering.startswith("-")
    order = [(F(f) if isinstance(f, str) else f) for f in fields]
    order = [e.desc() if descending else e.asc() for e in order]
    return qs.order_by(*order, "-id"), queue


def _tickets(rows: list[Task]) -> dict[int, str]:
    ids = [t.object_id for t in rows if t.object_type == "T"]
    return dict(Ticket.objects.filter(pk__in=ids).values_list("pk", "number"))


def row_payload(t: Task, numbers: dict[int, str]) -> dict:
    cdata = getattr(t, "cdata", None)
    return {
        "id": t.pk,
        "number": t.number or "",
        "title": (cdata.title if cdata else "") or "",
        "open": tasks.is_open(t),
        "overdue": bool(t.flags & tasks.OVERDUE),
        "department": {"id": t.dept_id, "name": content_i18n.dept_name(t.dept)} if t.dept else None,
        "assignee": tasks.assignee_name(t),
        "ticket": {"id": t.object_id, "number": numbers[t.object_id]} if t.object_type == "T" and t.object_id in numbers else None,
        "created": t.created,
        "updated": t.updated,
        "due": t.duedate,
        "closed": t.closed,
    }


def detail(staff, task_id: int) -> dict:
    task = tasks.find(staff, task_id)
    out = row_payload(task, _tickets([task]))
    out["title"] = tasks.title_of(task)
    out["assigned"] = tasks.is_assigned(task)
    out["mine"] = task.staff_id == staff.pk
    out["agent"] = person(task.staff) if task.staff_id else None
    out["team"] = {"id": task.team.pk, "name": content_i18n.team_name(task.team)} if task.team_id and task.team else None
    out["can"] = tasks.can_payload(staff, task)
    thread = Thread.objects.filter(object_id=task.pk, object_type=tasks.OBJECT).first()
    entries = list(shown().filter(thread=thread).select_related("staff", "user").order_by("created", "pk")) if thread else []
    att = attachments_of([e.pk for e in entries])
    payloads = [entry_payload(e, att.get(e.pk, [])) for e in entries]
    for entry, payload in zip(entries, payloads, strict=True):
        # inline pictures point at the task's own download, not a ticket's
        for a in att.get(entry.pk, []):
            if a["inline"]:
                payload["body"] = payload["body"].replace(f"cid:{a['_key']}", f"/api/v1/tasks/{task.pk}/attachments/{a['id']}")
    allowed = tasks.task_permissions(staff, task)
    out["thread"] = {"id": thread.pk if thread else None,
                     "entries": [screen_extras(e, p) | {"editable": can_edit_entry(staff, task, e, allowed)}
                                 for e, p in zip(entries, payloads, strict=True)]}
    return out


def can_edit_entry(staff, task, entry: ThreadEntry, allowed: set[str]) -> bool:
    """TEA_EditThreadEntry: your own message, or any as the department's manager or with "thread.edit"."""
    if not (entry.staff_id or entry.user_id):
        return False
    return entry.staff_id == staff.pk or task.dept.manager_id == staff.pk or "thread.edit" in allowed


def _editable(staff, task_id: int, entry_id: int) -> tuple:
    task = tasks.find(staff, task_id)
    entry = shown().filter(pk=entry_id, thread=tasks.thread_of(task)).select_related("staff", "user", "thread").first()
    if entry is None:
        raise Problem(404, "not-found", "No such entry")
    if not can_edit_entry(staff, task, entry, tasks.task_permissions(staff, task)):
        raise Problem(403, "forbidden", "Permission denied")
    return task, entry


class TaskEntry(APIView):
    def get(self, request, task_id: int, entry_id: int):
        _, entry = _editable(request.user.staff, task_id, entry_id)
        return Response(edit_source(entry) | {"can_resend": False})

    def put(self, request, task_id: int, entry_id: int):
        data = EditInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        task, old = _editable(staff, task_id, entry_id)
        entry = rewrite(old, data.validated_data["title"], data.validated_data["body"], staff, client_ip(request), False)
        return Response({"entry": entry_payload(entry), "replaced": entry_id, "task": detail(staff, task.pk)})


class CreateInput(serializers.Serializer):
    title = serializers.CharField(max_length=255, allow_blank=True)
    description = serializers.CharField(max_length=60000, allow_blank=True, trim_whitespace=False)
    format = serializers.ChoiceField(choices=["text", "html"], required=False, default="text")
    ticket = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    department = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    due = serializers.DateTimeField(required=False, allow_null=True, default=None)
    assignee = AssigneeField(required=False, allow_null=True, default=None)
    attachments = serializers.ListField(child=serializers.CharField(max_length=120), required=False, default=list, max_length=20)
    from_entry = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)


class TaskList(APIView):
    def get(self, request):
        staff = request.user.staff
        qs, queue = listed(staff, request.query_params)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        numbers = _tickets(page)
        response = paginator.get_paginated_response([row_payload(t, numbers) for t in page])
        response.data["queue"] = queue
        response.data["stats"] = {name: _queue(Task.objects.filter(tasks.visible_tasks(staff)), staff, name).count()
                                  for name in QUEUES}
        response.data["can"] = {name: tasks.has_anywhere(staff, permission) for name, permission in (
            ("create", tasks.CREATE), ("assign", tasks.ASSIGN), ("transfer", tasks.TRANSFER), ("delete", tasks.DELETE))}
        return response

    def post(self, request):
        data = CreateInput(data=request.data)
        data.is_valid(raise_exception=True)
        v, staff = data.validated_data, request.user.staff
        ticket = visible_ticket(staff, v["ticket"]) if v["ticket"] else None
        origin = from_entry.find(staff, v["from_entry"]) if v["from_entry"] else None
        description = v["description"]
        if origin and v["format"] == "html":
            description = from_entry.restore(staff, v["from_entry"], description)
        task = tasks.open_task(
            staff, ticket=ticket, title=v["title"], description=description, fmt=v["format"], dept_id=v["department"],
            due=v["due"], assignee=_who(v["assignee"]), uploads=files.by_tokens(v["attachments"]), ip=client_ip(request))
        if origin:
            from_entry.copy_files(origin[0], ThreadEntry.objects.filter(thread=tasks.thread_of(task)).order_by("pk").first())
        response = Response(detail(staff, task.pk), status=status.HTTP_201_CREATED)
        response["Location"] = f"/api/v1/tasks/{task.pk}"
        return response


class TaskExport(APIView):
    def get(self, request):
        staff = request.user.staff
        qs, _ = listed(staff, request.query_params)
        rows = list(qs[:MAX_EXPORT])
        numbers = _tickets(rows)
        subjects = dict(TicketCdata.objects.filter(ticket_id__in=list(numbers)).values_list("ticket_id", "subject"))
        out = io.StringIO()
        writer = csv.writer(out, delimiter=exports.delimiter(request))
        writer.writerow([tr(h) for h in (N_("Task Number"), N_("Title"), N_("Department"), N_("Status"), N_("Assignee"), N_("Ticket Number"), N_("Ticket Subject"), N_("Date Created"), N_("Due Date"), N_("Closed Date"))])
        for t in rows:
            cdata = getattr(t, "cdata", None)
            writer.writerow([exports.safe_cell(v) for v in (
                t.number, cdata.title if cdata else "", content_i18n.dept_name(t.dept) if t.dept else "", tr("Open") if tasks.is_open(t) else tr("Closed"),
                tasks.assignee_name(t), numbers.get(t.object_id, "") if t.object_type == "T" else "",
                subjects.get(t.object_id, "") if t.object_type == "T" else "",
                exports.stamp(t.created, staff, plain=True), exports.stamp(t.duedate, staff, plain=True),
                exports.stamp(t.closed, staff, plain=True))])
        return exports.download(f"Tasks-{datetime.now(UTC):%Y%m%d}.csv", "text/csv; charset=utf-8",
                                ("\ufeff" + out.getvalue()).encode())


class ChangeInput(serializers.Serializer):
    status = serializers.ChoiceField(choices=["open", "closed"], required=False)
    assignee = AssigneeField(required=False)
    claim = serializers.BooleanField(required=False, default=False)
    comments = serializers.CharField(max_length=60000, required=False, allow_blank=True, default="")


class CommentInput(serializers.Serializer):
    comments = serializers.CharField(max_length=60000, required=False, allow_blank=True, default="")


class TaskDetail(APIView):
    def get(self, request, task_id: int):
        return Response(detail(request.user.staff, task_id))

    def patch(self, request, task_id: int):
        data = ChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        v, staff = data.validated_data, request.user.staff
        task = tasks.find(staff, task_id)
        wanted = [key for key in ("status", "assignee", "claim") if v.get(key)]
        if len(wanted) != 1:
            raise Problem(422, "invalid", "Send one of status, assignee or claim")
        if wanted[0] == "status":
            tasks.set_status(task, v["status"], v["comments"], staff)
        elif wanted[0] == "claim":
            tasks.assign(task, "staff", staff.pk, staff, comments=v["comments"], claim=True)
        else:
            tasks.assign(task, *_who(v["assignee"]), staff, comments=v["comments"])
        return Response(detail(staff, task_id))

    def delete(self, request, task_id: int):
        data = CommentInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        tasks.delete(tasks.find(staff, task_id), data.validated_data["comments"], staff)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TransferInput(CommentInput):
    department = serializers.IntegerField(min_value=1)


class TaskTransfer(APIView):
    def post(self, request, task_id: int):
        data = TransferInput(data=request.data)
        data.is_valid(raise_exception=True)
        v, staff = data.validated_data, request.user.staff
        tasks.transfer(tasks.find(staff, task_id), v["department"], v["comments"], staff)
        # the agent may have moved the task out of their own sight
        if not Task.objects.filter(tasks.visible_tasks(staff), pk=task_id).exists():
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(detail(staff, task_id))


class EntryInput(serializers.Serializer):
    type = serializers.ChoiceField(choices=["response", "note"])
    body = serializers.CharField(allow_blank=True, max_length=60000, trim_whitespace=False)
    title = serializers.CharField(allow_blank=True, required=False, max_length=255, default="")
    status = serializers.ChoiceField(choices=["open", "closed"], required=False, allow_null=True, default=None)
    format = serializers.ChoiceField(choices=["text", "html"], required=False, default="text")
    attachments = serializers.ListField(child=serializers.CharField(max_length=120), required=False, default=list, max_length=20)


class TaskEntries(APIView):
    def post(self, request, task_id: int):
        data = EntryInput(data=request.data)
        data.is_valid(raise_exception=True)
        v, staff = data.validated_data, request.user.staff
        entry = tasks.post(tasks.find(staff, task_id), v["type"], v["body"], v["title"], v["status"], staff, fmt=v["format"],
                           uploads=files.by_tokens(v["attachments"]), ip=client_ip(request))
        entry = ThreadEntry.objects.select_related("staff", "user").get(pk=entry.pk)
        response = Response({"entry": entry_payload(entry), "task": detail(staff, task_id)}, status=status.HTTP_201_CREATED)
        response["Location"] = f"/api/v1/tasks/{task_id}"
        return response


class TaskAttachment(APIView):
    def get(self, request, task_id: int, attachment_id: int):
        task = tasks.find(request.user.staff, task_id)
        att = Attachment.objects.filter(pk=attachment_id, type=files.ENTRY).select_related("file").first()
        if att is None or not ThreadEntry.objects.filter(
                pk=att.object_id, thread__object_id=task.pk, thread__object_type=tasks.OBJECT).exists():
            raise Problem(404, "not-found", "No such attachment")
        response = HttpResponse(files.content(att.file), content_type=att.file.type or "application/octet-stream")
        response["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(att.name or att.file.name)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "sandbox"
        return response


class FieldsInput(serializers.Serializer):
    values = serializers.DictField(required=False, default=dict)
    note = serializers.CharField(max_length=60000, required=False, allow_blank=True, default="")


class TaskFields(APIView):
    def get(self, request, task_id: int):
        task = tasks.find(request.user.staff, task_id)
        tasks.require(task, request.user.staff, tasks.EDIT)
        return Response({"groups": tasks.field_groups(task)})

    def patch(self, request, task_id: int):
        data = FieldsInput(data=request.data)
        data.is_valid(raise_exception=True)
        v, staff = data.validated_data, request.user.staff
        tasks.update_fields(tasks.find(staff, task_id), v["values"], v["note"], staff)
        return Response({"task": detail(staff, task_id), "groups": tasks.field_groups(tasks.find(staff, task_id))})


class BulkInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=MAX_BULK)
    action = serializers.ChoiceField(choices=["assign", "transfer", "delete"])
    assignee = AssigneeField(required=False, default=None)
    department = serializers.IntegerField(min_value=1, required=False, default=None)


class TaskBulk(APIView):
    def post(self, request):
        data = BulkInput(data=request.data)
        data.is_valid(raise_exception=True)
        v, staff = data.validated_data, request.user.staff
        action = v["action"]
        permission = {"assign": tasks.ASSIGN, "transfer": tasks.TRANSFER, "delete": tasks.DELETE}[action]
        if not tasks.has_anywhere(staff, permission):
            raise Problem(403, "forbidden", "Permission denied")
        if action == "assign":
            if v["assignee"] is None:
                raise Problem(422, "invalid", "Unknown assignee")
            kind, who = _who(v["assignee"])
            if not (Team if kind == "team" else Staff).objects.filter(pk=who).exists():
                raise Problem(422, "invalid", "Unknown assignee")
        if action == "transfer" and not Department.objects.filter(pk=v["department"] or 0).exists():
            raise Problem(422, "invalid", "Department selection is required")
        done = failed = 0
        for task_id in dict.fromkeys(v["ids"]):
            try:
                task = tasks.find(staff, task_id)
                if action == "delete":
                    tasks.delete(task, "", staff)
                elif action == "transfer":
                    tasks.transfer(task, v["department"], "", staff)
                else:
                    if not tasks.is_open(task):
                        raise Problem(422, "invalid", "Closed")
                    tasks.assign(task, kind, who, staff)
                done += 1
            except Problem:
                failed += 1
        return Response({"done": done, "failed": failed})


class TaskPrint(APIView):
    def get(self, request, task_id: int):
        staff = request.user.staff
        task = tasks.find(staff, task_id)
        data = exports.task_pdf(task, staff, exports.paper_of(request, staff), True)
        return exports.download(f"Task-{exports.safe_name(task.number)}.pdf", "application/pdf", data)
