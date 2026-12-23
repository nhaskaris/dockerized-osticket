"""Referrals, editing and resending an entry, and reply drafts of a ticket (ajax.tickets.php, class.thread_actions.php,
ajax.draft.php)."""

import html

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Attachment, Department, Draft, Staff, Team, ThreadEntry, ThreadReferral

from . import actions, content_i18n, entries, files, richtext
from . import permissions as perm
from .clientip import client_ip
from .mail import notices
from .permissions import ticket_permissions
from .problems import Problem
from .ticket_views import visible_ticket
from .views import attachments_of, screen_entry

KINDS = {"staff": ("S", Staff), "team": ("E", Team), "department": ("D", Department)}
TEAM_ACTIVE = 0x1


def _name(target) -> str:
    if isinstance(target, Staff):
        return " ".join(filter(None, [target.firstname, target.lastname])) or target.username
    return content_i18n.dept_name(target) if isinstance(target, Department) else target.name


def _referrable(ticket) -> dict[str, list]:
    agents = Staff.objects.filter(isactive=True).exclude(dept_id=ticket.dept_id).exclude(pk=ticket.staff_id or 0)
    teams = [t for t in Team.objects.order_by("name") if t.flags & TEAM_ACTIVE and t.pk != ticket.team_id]
    depts = [d for d in Department.objects.order_by("name")
             if not d.flags & actions.DEPT_ARCHIVED and d.pk != ticket.dept_id]
    return {"staff": list(agents.order_by("firstname", "lastname")), "team": teams, "department": depts}


def _require_refer(staff, ticket) -> None:
    if not actions.is_manager(staff, ticket):
        actions.require(ticket_permissions(staff, ticket), perm.REFER)


class ReferralInput(serializers.Serializer):
    type = serializers.ChoiceField(choices=list(KINDS))
    id = serializers.IntegerField(min_value=1)
    comments = serializers.CharField(allow_blank=True, required=False, default="", max_length=60000, trim_whitespace=False)


def _referrals(ticket) -> list[dict]:
    out = []
    for row in ThreadReferral.objects.filter(thread=actions.thread_of(ticket)).order_by("pk"):
        kind, model = next(((k, m) for k, (code, m) in KINDS.items() if code == row.object_type), (None, None))
        target = model.objects.filter(pk=row.object_id).first() if model else None
        if target:
            out.append({"id": row.pk, "type": kind, "name": _name(target)})
    return out


class Referrals(APIView):
    def get(self, request, ticket_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        _require_refer(staff, ticket)
        return Response({"results": _referrals(ticket), "targets": {
            kind: [{"id": t.pk, "name": _name(t)} for t in found] for kind, found in _referrable(ticket).items()}})

    @transaction.atomic
    def post(self, request, ticket_id: int):
        data = ReferralInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        _require_refer(staff, ticket)
        kind, wanted = data.validated_data["type"], data.validated_data["id"]
        target = next((t for t in _referrable(ticket)[kind] if t.pk == wanted), None)
        if target is None:
            raise Problem(422, "invalid", "Unknown referral", errors={"id": ["Unknown referral"]})
        thread, code = actions.thread_of(ticket), KINDS[kind][0]
        if ThreadReferral.objects.filter(thread=thread, object_id=target.pk, object_type=code).exists():
            raise Problem(422, "invalid", "Unable to refer ticket", errors={"id": ["Unable to refer ticket"]})
        ThreadReferral.objects.create(thread=thread, object_id=target.pk, object_type=code, created=timezone.now())
        key = {"staff": "staff", "team": "team", "department": "dept"}[kind]
        actions.log_event(ticket, staff, "referred", {key: [target.pk, _name(target)] if kind == "staff" else target.pk})
        if data.validated_data["comments"].strip():
            actions.post_entry(ticket, "note", data.validated_data["comments"], "Referral", None, staff,
                               ticket_permissions(staff, ticket), client_ip(request))
        return Response({"results": _referrals(ticket)}, status=status.HTTP_201_CREATED)


class Referral(APIView):
    def delete(self, request, ticket_id: int, referral_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        _require_refer(staff, ticket)
        if not ThreadReferral.objects.filter(pk=referral_id, thread=actions.thread_of(ticket)).delete()[0]:
            raise Problem(404, "not-found", "No such referral")
        return Response(status=status.HTTP_204_NO_CONTENT)


def can_edit(staff, ticket, entry: ThreadEntry, permissions: set[str]) -> bool:
    if not (entry.staff_id or entry.user_id):
        return False
    return entry.staff_id == staff.pk or actions.is_manager(staff, ticket) or perm.EDIT_ENTRY in permissions


def _editable(staff, ticket, entry_id: int) -> ThreadEntry:
    entry = entries.shown().filter(pk=entry_id, thread=actions.thread_of(ticket)).select_related("staff", "user", "thread").first()
    if entry is None:
        raise Problem(404, "not-found", "No such entry")
    if not can_edit(staff, ticket, entry, ticket_permissions(staff, ticket)):
        raise actions.denied()
    return entry


def _source(body: str, fmt: str) -> str:
    return richtext.clean(body) if fmt == "html" else html.unescape(body)


def _history(entry: ThreadEntry) -> list[dict]:
    out, seen = [], {entry.pk}
    parent = entry.pid
    while parent and parent.pk not in seen and parent.flags & entries.HIDDEN:
        seen.add(parent.pk)
        out.append({"title": html.unescape(parent.title or ""), "body": _source(parent.body, parent.format),
                    "format": parent.format, "updated": parent.updated})
        parent = parent.pid
    return out


class EditInput(serializers.Serializer):
    title = serializers.CharField(allow_blank=True, required=False, default="", max_length=255)
    body = serializers.CharField(max_length=60000, trim_whitespace=False)
    resend = serializers.BooleanField(required=False, default=False)
    signature = serializers.ChoiceField(choices=["none", "mine", "dept"], required=False, default="none")


@transaction.atomic
def rewrite(old: ThreadEntry, title: str, body: str, staff: Staff, ip: str, guard: bool) -> ThreadEntry:
    """The edit is a new entry in the old one's place; the old one is kept, hidden, as its history."""
    title = html.escape(title.strip(), quote=True)[:255]
    clean = richtext.clean(body) if old.format == "html" else actions.plain_body(body)
    if richtext.is_blank(clean) if old.format == "html" else not body.strip():
        raise Problem(422, "invalid", "Response required", errors={"body": ["Response required"]})
    if clean == old.body and title == (old.title or "") and not guard:
        return old
    parent = old.pid_id
    entry = ThreadEntry.objects.create(
        thread=old.thread, pid_id=old.pk, staff=old.staff, user=old.user, type=old.type, poster=old.poster, source=old.source,
        title=title, body=clean, format=old.format, ip_address=ip, recipients=old.recipients, created=old.created,
        updated=timezone.now(), flags=(old.flags & ~(entries.HIDDEN | entries.GUARDED)) | entries.EDITED
        | (entries.GUARDED if guard else 0), editor=staff.pk, editor_type="S")
    attached = Attachment.objects.filter(type=files.ENTRY, object_id=old.pk)
    attached.filter(inline=0).update(object_id=entry.pk)
    for row in attached.filter(inline=1):
        Attachment.objects.create(object_id=entry.pk, type=row.type, file_id=row.file_id, name=row.name, inline=1, lang=row.lang)
    replace = (old.flags & entries.EDITED and not old.flags & entries.GUARDED
               and old.editor == staff.pk and old.editor_type == "S" and parent)
    if replace:  # editing your own unsent edit again keeps one step of history, not one per save
        ThreadEntry.objects.filter(pk=entry.pk).update(pid_id=parent)
        Attachment.objects.filter(type=files.ENTRY, object_id=old.pk).delete()
        ThreadEntry.objects.filter(pk=old.pk).delete()
    else:
        ThreadEntry.objects.filter(pk=old.pk).update(flags=old.flags | entries.HIDDEN)
    return ThreadEntry.objects.select_related("staff", "user", "thread").get(pk=entry.pk)


def edit_source(entry: ThreadEntry) -> dict:
    return {"id": entry.pk, "title": html.unescape(entry.title or ""), "body": _source(entry.body, entry.format),
            "format": entry.format, "history": _history(entry)}


class Entry(APIView):
    def get(self, request, ticket_id: int, entry_id: int):
        staff = request.user.staff
        entry = _editable(staff, visible_ticket(staff, ticket_id), entry_id)
        return Response(edit_source(entry) | {"can_resend": bool(entry.type == ThreadEntry.RESPONSE and entry.staff_id)})

    def put(self, request, ticket_id: int, entry_id: int):
        data = EditInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        old = _editable(staff, ticket, entry_id)
        values = data.validated_data
        resend = values["resend"] and old.type == ThreadEntry.RESPONSE and bool(old.staff_id)
        entry = rewrite(old, values["title"], values["body"], staff, client_ip(request), resend)
        sent = False
        if resend:
            to_all = bool(entry.flags & entries.REPLY_ALL)
            sent = notices.send_reply(ticket, entry, staff, signature=values["signature"],
                                      reply_to="all" if to_all else "user")
            actions.log_event(ticket, staff, "resent", {"entry": entry.pk})
            ThreadEntry.objects.filter(pk=entry.pk).update(flags=entry.flags | entries.RESENT)
        payload = screen_entry(entry, attachments_of([entry.pk]).get(entry.pk, []), ticket.pk)
        return Response({"entry": payload, "replaced": entry_id, "sent": sent})


class DraftInput(serializers.Serializer):
    body = serializers.CharField(allow_blank=True, max_length=60000, trim_whitespace=False)


class TicketDraft(APIView):
    """One autosaved text per agent, ticket and box; posting the reply or note removes it."""

    def _rows(self, request, ticket_id: int, kind: str):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        return Draft.objects.filter(namespace=f"ticket.{kind}.{ticket.pk}", staff=staff)

    def get(self, request, ticket_id: int, kind: str):
        row = self._rows(request, ticket_id, kind).order_by("-pk").first()
        return Response({"body": row.body if row else ""})

    def put(self, request, ticket_id: int, kind: str):
        data = DraftInput(data=request.data)
        data.is_valid(raise_exception=True)
        body, rows, now = data.validated_data["body"], self._rows(request, ticket_id, kind), timezone.now()
        if not body.strip():
            rows.delete()
        elif not rows.update(body=body, updated=now):
            Draft.objects.create(staff=request.user.staff, namespace=f"ticket.{kind}.{ticket_id}", body=body,
                                 created=now, updated=now)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def delete(self, request, ticket_id: int, kind: str):
        self._rows(request, ticket_id, kind).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
