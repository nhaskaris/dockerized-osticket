"""Creating, reading, answering and assigning tickets with an API key."""

from urllib.parse import quote

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.response import Response

from osticket.models import Attachment, Department, HelpTopic, Staff, Team, ThreadEntry, TicketStatus

from .. import actions, files, webhooks
from .. import permissions as perm
from ..directory import invalid
from ..i18n import N_
from ..mail import notices
from ..problems import Problem
from . import auth, payload
from .create import create_ticket, source

TYPES = {"M": "Message", "R": "Response", "N": "Note"}
SORTS = {"created": "created", "updated": "updated", "number": "number", "subject": "cdata__subject"}
AGENT_MAY = {perm.REPLY, perm.CLOSE, perm.ASSIGN, perm.TRANSFER}
REPLY_FIELDS = {"message", "staffId", "source", "is_note", "status", "alert", "attachments", "topicId", "deptId", "teamId"}


def _iso(value) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def summary(ticket) -> dict:
    cdata = getattr(ticket, "cdata", None)
    user = ticket.user
    return {"id": ticket.pk, "number": ticket.number, "subject": cdata.subject if cdata else "",
            "status": ticket.status.name if ticket.status else None, "owner": user.name if user else None,
            "email": user.default_email.address if user and user.default_email else "",
            "created": _iso(ticket.created), "updated": _iso(ticket.updated)}


def _related(queryset):
    return queryset.select_related("status", "user", "user__default_email", "cdata")


class Create(auth.KeyView):
    def post(self, request):
        key = auth.require(request, "create")
        with webhooks.held():
            ticket = create_ticket(key, request)
        return HttpResponse(ticket.number, status=201, content_type="text/plain; charset=utf-8")


class TicketList(auth.KeyView):
    def get(self, request):
        key = auth.require(request, "read")
        params = request.query_params
        found = auth.tickets(key)
        for name, lookup, time in (("start_date", "created__gte", "00:00:00"), ("end_date", "created__lte", "23:59:59")):
            if raw := params.get(name):
                when = parse_datetime(f"{raw} {time}") if parse_date(raw) else parse_datetime(raw)
                if when is None:
                    raise invalid(name, "Invalid date")
                found = found.filter(**{lookup: when if timezone.is_aware(when) else timezone.make_aware(when)})
        try:
            limit = min(1000, max(1, int(params.get("limit", 100))))
            offset = max(0, int(params.get("offset", 0)))
        except ValueError:
            raise invalid("limit", "Enter a valid number") from None
        column = SORTS.get(params.get("sort_by", ""), "created")
        order = column if params.get("sort_order", "").upper() == "ASC" else f"-{column}"
        rows = _related(found).order_by(order, "-pk")[offset:offset + limit]
        return Response({"total": found.count(), "limit": limit, "offset": offset, "tickets": [summary(t) for t in rows]})


class TicketDetail(auth.KeyView):
    def get(self, request, ref: str):
        key = auth.require(request, "read")
        ticket = auth.ticket(key, ref)
        entries = ThreadEntry.objects.filter(thread__object_id=ticket.pk, thread__object_type="T").order_by("pk")
        out = summary(_related(auth.tickets(key)).get(pk=ticket.pk))
        out["thread"] = [{"id": e.pk, "type": TYPES.get(e.type, e.type), "poster": e.poster, "created": _iso(e.created),
                          "body": e.body,
                          "attachments": [{"file_id": a.file_id, "name": a.name or a.file.name}
                                          for a in Attachment.objects.filter(type="H", object_id=e.pk).select_related("file")]}
                         for e in entries]
        return Response(out)


class TicketFile(auth.KeyView):
    def get(self, request, ref: str, file_id: int):
        key = auth.require(request, "read")
        ticket = auth.ticket(key, ref)
        entries = ThreadEntry.objects.filter(thread__object_id=ticket.pk, thread__object_type="T").values("pk")
        found = Attachment.objects.filter(type="H", file_id=file_id, object_id__in=entries).select_related("file").first()
        if found is None:
            raise Problem(404, "not-found", N_("Attachment not found"))
        response = HttpResponse(files.content(found.file), content_type=found.file.type or "application/octet-stream")
        response["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(found.name or found.file.name)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "sandbox"
        return response


def _agent(value, field: str = "staffId") -> Staff:
    found = Staff.objects.filter(pk=value).first() if str(value or "").isdigit() else None
    if found is None or not found.isactive:
        raise invalid(field, "Agent not found")
    return found


def _named(model, value, column: str, field: str):
    """By id, else by name; None when the request leaves it out."""
    if value in (None, ""):
        return None
    found = model.objects.filter(pk=value).first() if str(value).isdigit() else model.objects.filter(**{column: value}).first()
    if found is None:
        raise invalid(field, "Unknown or invalid ID")
    return found


def _status(value) -> TicketStatus | None:
    if value in (None, ""):
        return None
    found = (TicketStatus.objects.filter(pk=value).first() if str(value).isdigit()
             else TicketStatus.objects.filter(state=str(value)).order_by("sort", "pk").first())
    if found is None:
        raise invalid("status", "Unknown status")
    return found


class Reply(auth.KeyView):
    def post(self, request, ref: str):
        key = auth.require(request, "reply")
        data = payload.body(request, REPLY_FIELDS)
        ticket = auth.ticket(key, ref)
        if data.get("staffId") in (None, ""):
            raise invalid("staffId", "staffId is required")
        agent = _agent(data["staffId"])
        text, fmt = payload.message(data.get("message"))
        if not text.strip():
            raise invalid("message", "Message is required")
        sent = payload.attachments(data.get("attachments"))
        note = bool(data.get("is_note"))
        alert = bool(data.get("alert", True))
        topic = _named(HelpTopic, data.get("topicId"), "topic", "topicId")
        dept = _named(Department, data.get("deptId"), "name", "deptId")
        team = _named(Team, data.get("teamId"), "name", "teamId")
        status = _status(data.get("status"))
        origin = source(data["source"]) if data.get("source") else None
        # a change must not move the ticket out of what the key may touch
        auth.check_limits(key, dept.pk if dept else (topic.dept_id if topic and topic.dept_id else ticket.dept_id),
                          topic.pk if topic else ticket.topic_id)

        with transaction.atomic(), webhooks.held():
            stored = [files.store(n, content, mime) for n, mime, content in sent]
            entry = actions.post_entry(ticket, "note" if note else "response", text, "", None, agent, AGENT_MAY,
                                       auth.client_ip(request)[:64], alert=alert, fmt=fmt, files=stored,
                                       reply_to="all" if alert and not note else "none")
            ticket.refresh_from_db()
            changed = {}
            if topic and topic.pk != ticket.topic_id:
                changed["topic_id"] = [ticket.topic_id, topic.pk]
                ticket.topic = topic
                if topic.sla_id:
                    ticket.sla = topic.sla
                dept = dept or (topic.dept if topic.dept_id else None)
            if origin and origin != ticket.source:
                changed["source"] = [ticket.source, origin]
                ticket.source = origin
            if changed:
                ticket.updated = timezone.now()
                ticket.save()
                actions.log_event(ticket, agent, "edited", changed)
            if dept and dept.pk != ticket.dept_id:
                actions.transfer(ticket, dept, "", False, agent, AGENT_MAY, auth.client_ip(request)[:64])
                ticket.refresh_from_db()
            if team and team.pk != ticket.team_id:
                actions.assign(ticket, "team", team.pk, agent, AGENT_MAY, alert=alert)
                ticket.refresh_from_db()
            if status:
                actions.set_status(ticket, status, agent, AGENT_MAY)
            if alert and not note:
                mailed = ThreadEntry.objects.select_related("staff", "user", "thread").get(pk=entry.pk)
                actions.after_commit(lambda: notices.send_reply(ticket, mailed, agent, signature="none", reply_to="all"))
        ticket.refresh_from_db()
        return Response({"ticket": ticket.number, "entry_id": entry.pk, "status": ticket.status.name}, status=201)


class Assign(auth.KeyView):
    def post(self, request, ref: str):
        key = auth.require(request, "assign")
        data = payload.body(request, {"staffId", "actorId", "comments", "alert"})
        if "staffId" not in data:
            raise invalid("staffId", "staffId is required (0 to unassign)")
        ticket = auth.ticket(key, ref)
        if ticket.status.state == "closed":
            raise Problem(409, "closed", N_("Ticket is closed"))
        actor = _agent(data["actorId"], "actorId") if data.get("actorId") else None
        by = actor or notices.system_actor()
        if actor is None:
            by.username = "API"  # the name in the ticket's history
        alert = bool(data.get("alert", True))
        comments = str(data.get("comments") or "").strip()
        with transaction.atomic(), webhooks.held():
            if str(data["staffId"] or "0") == "0":
                if current := ticket.staff:
                    ticket.staff, ticket.updated = None, timezone.now()
                    ticket.save()
                    name = f"{current.firstname} {current.lastname}".strip()
                    actions.log_event(ticket, by, "released", {"staff": [current.pk, name]})
            else:
                agent = _agent(data["staffId"])
                if agent.onvacation:
                    raise invalid("staffId", "Agent is unavailable for assignment")
                if agent.pk != ticket.staff_id:
                    actions.assign(ticket, "staff", agent.pk, by, AGENT_MAY, comments=comments if actor else "",
                                   ip=auth.client_ip(request)[:64], alert=alert)
                    if comments and actor is None:  # a note needs an author: this one is the program's
                        now = timezone.now()
                        ThreadEntry.objects.create(
                            thread=actions.thread_of(ticket), pid_id=None, staff=None, user=None, type=ThreadEntry.NOTE, flags=0,
                            poster="API", source="", title=f"Ticket Assigned to {agent.firstname} {agent.lastname}".strip(),
                            body=actions.plain_body(comments), format="text", ip_address=auth.client_ip(request)[:64],
                            created=now, updated=now)
        ticket.refresh_from_db()
        who, team = ticket.staff, ticket.team
        return Response({"ticket": ticket.number,
                         "assignee": {"id": who.pk, "name": f"{who.firstname} {who.lastname}".strip()} if who else None,
                         "team": team.name if team else None})
