"""The tickets of the portal: the list, one ticket with its conversation, and replying (include/client/api/tickets.php)."""

import html
import json
from urllib.parse import quote

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from osticket.models import (
    Attachment,
    Department,
    FormEntry,
    FormEntryValue,
    HelpTopic,
    Organization,
    Staff,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEvent,
    Ticket,
    TicketCdata,
)

from . import (
    actions,
    content_i18n,
    directory,
    exports,
    field_files,
    fields,
    files,
    portal_fields,
    richtext,
    webhooks,
)
from .admin_common import validated
from .entries import shown
from .fields import EXT_STORED
from .i18n.current import say
from .mail import intake
from .mail.notices import system_actor
from .mail.parse import Incoming
from .mail.text import html_to_text
from .organizations import PRIMARY_CONTACT, SHARE_ALL, SHARE_PRIMARY
from .portal import PortalView, Visitor, core, require_visitor, switched_on
from .portal_fields import CLIENT_EDIT, CLIENT_VIEW
from .problems import Problem
from .profile import avatar_url, picture_url
from .queues import keyword_rank
from .users import email_of
from .views import attachments_of, show_inline_images

PAGE_SIZE = 25
SORTS = {"id": "number", "subject": "cdata", "status": "status__name", "dept": "dept__name", "date": "created"}
EVENTS = {"created": "Created", "closed": "Closed", "reopened": "Reopened", "edited": "Edited",
          "collab": "Collaborators updated", "merged": "Merged"}
NOT_FOUND = Problem(404, "not-found", "Unknown or invalid ticket ID.")


def _shares_org(who: Visitor) -> bool:
    org = who.user.org
    if who.guest or org is None:
        return False
    flags = Organization.objects.filter(pk=org.pk).values_list("status", flat=True).first() or 0
    return bool(flags & SHARE_ALL or (flags & SHARE_PRIMARY and who.user.status & PRIMARY_CONTACT))


def _collaborating(who: Visitor) -> list[int]:
    return list(ThreadCollaborator.objects.filter(user=who.user, thread__object_type="T")
                .values_list("thread__object_id", flat=True))


def _listed_for(who: Visitor) -> Q:
    mine = Q(user_id=who.user.pk)
    if switched_on("collaborator_ticket_visibility", "1"):
        mine |= Q(pk__in=_collaborating(who))
    if _shares_org(who):
        mine |= Q(user_id__in=type(who.user).objects.filter(org_id=who.user.org_id).values("pk"))
    return mine


def may_see(who: Visitor, ticket: Ticket) -> bool:
    if who.guest:
        return ticket.pk == who.ticket_id
    if ticket.user_id == who.user.pk or ticket.pk in _collaborating(who):
        return True
    if _shares_org(who) and ticket.user and ticket.user.org_id == who.user.org_id:
        return True
    if not ticket.flags & actions.FLAG_LINKED:  # a ticket others were merged into
        return any(may_see(who, child) for child in Ticket.objects.filter(ticket_pid_id=ticket.pk))
    return False


def find(request, ticket_id: int) -> tuple[Visitor, Ticket]:
    who = require_visitor(request)
    if who.must_change_password:
        raise Problem(403, "password-change-required", "You must change your password first.")
    ticket = Ticket.objects.filter(pk=ticket_id).select_related("status", "dept", "topic", "user").first()
    if ticket is None or not may_see(who, ticket):
        raise NOT_FOUND  # the same answer whether or not the number exists
    return who, ticket


def _merged_away(ticket: Ticket) -> int:
    return ticket.ticket_pid_id if ticket.ticket_pid_id and not ticket.flags & actions.FLAG_LINKED else 0


def _closed_for_good(ticket: Ticket) -> bool:
    return ticket.status.state == "closed" and not actions._reopenable(ticket)


def _public_department(ticket: Ticket) -> str:
    dept = ticket.dept
    if dept is None or not dept.ispublic:
        dept = Department.objects.filter(pk=int(core("default_dept_id") or 0)).first()
    return content_i18n.dept_name(dept) if dept else ""


class Tickets(PortalView):
    parser_classes = [JSONParser, MultiPartParser]

    def post(self, request):
        from .portal_open import open_ticket  # late: it uses this module's upload checks

        return open_ticket(request)

    def get(self, request):
        who = require_visitor(request)
        if who.guest:
            return Response({"guest_ticket": who.ticket_id})
        if who.must_change_password:
            raise Problem(403, "password-change-required", "You must change your password first.")
        params = request.query_params
        state = "closed" if params.get("status", "").lower() == "closed" else "open"
        sort = params.get("sort", "date").lower() if params.get("sort", "").lower() in SORTS else "date"
        ascending = params.get("order", "").lower() == "asc"
        mine = Ticket.objects.filter(_listed_for(who))
        found = mine.filter(status__state=state)
        if (topic := params.get("topic_id", "")).isdigit() and int(topic):
            found = found.filter(topic_id=int(topic))
        keywords = params.get("keywords", "").strip()
        if keywords.isdigit():
            found = found.filter(number__startswith=keywords)
        elif len(keywords) > 2:
            subjects = TicketCdata.objects.filter(subject__icontains=keywords).values("ticket_id")
            bodies = ThreadEntry.objects.filter(thread__object_type="T", type__in=("M", "R"), body__icontains=keywords)
            found = found.filter(Q(pk__in=subjects) | Q(pk__in=bodies.values("thread__object_id")))
        total = found.count()
        page = int(params.get("page", "1")) if params.get("page", "1").isdigit() else 1
        column = SORTS[sort]
        if "sort" not in params and len(keywords) > 2 and not keywords.isdigit():  # best matches first
            sort = "relevance"
            ids = list(found.order_by(keyword_rank(keywords, ("M", "R")).desc(), "-created", "pk").values_list("pk", flat=True))
        elif column == "cdata":
            subjects = dict(TicketCdata.objects.filter(ticket_id__in=found.values("pk")).values_list("ticket_id", "subject"))
            ids = sorted(found.values_list("pk", flat=True), key=lambda pk: (subjects.get(pk) or "").lower(), reverse=not ascending)
        else:
            ids = list(found.order_by(column if ascending else f"-{column}", "pk").values_list("pk", flat=True))
        ids = ids[(max(page, 1) - 1) * PAGE_SIZE:][:PAGE_SIZE]
        rows = {t.pk: t for t in Ticket.objects.filter(pk__in=ids).select_related("status", "dept")}
        subjects = dict(TicketCdata.objects.filter(ticket_id__in=ids).values_list("ticket_id", "subject"))
        by_topic: dict[int, int] = {}
        for pk in mine.values_list("topic_id", flat=True):
            by_topic[pk] = by_topic.get(pk, 0) + 1
        return Response({
            "results": [{
                "id": t.pk, "number": t.number, "created": t.created, "status": content_i18n.status_name(t.status), "state": t.status.state,
                "subject": subjects.get(t.pk) or "", "department": _public_department(t),
                "unread": bool(t.isanswered and t.status.state == "open"), "collaborator": t.user_id != who.user.pk,
            } for t in (rows[i] for i in ids)],
            "total": total, "page": page, "pages": max(1, -(-total // PAGE_SIZE)), "page_size": PAGE_SIZE,
            "open": mine.filter(status__state="open").count(), "closed": mine.filter(status__state="closed").count(),
            "status": state, "sort": sort, "order": "asc" if ascending else "desc",
            "topics": [{"id": t.pk, "name": t.topic, "count": by_topic[t.pk]}
                       for t in HelpTopic.objects.filter(pk__in=list(by_topic)).order_by("topic")],
        })


# ---- one ticket ---------------------------------------------------------------------------------------------------

def _editable(field) -> bool:
    flags = field.flags or 0
    return bool(flags & CLIENT_VIEW and flags & CLIENT_EDIT and not flags & EXT_STORED) and (field.type in fields.KINDS or field.type == "files")


def _edit_fields(ticket: Ticket):
    for entry in FormEntry.objects.filter(object_type="T", object_id=ticket.pk).order_by("sort", "pk"):
        try:
            off = set(json.loads(entry.extra or "{}").get("disable") or [])
        except (ValueError, AttributeError):
            off = set()
        for field in directory.form_fields(entry.form_id):
            if _editable(field) and field.pk not in off:
                yield entry, field, FormEntryValue.objects.filter(entry=entry, field=field).first()


def _sections(ticket: Ticket) -> list[dict]:
    sections = []
    for entry in FormEntry.objects.filter(object_type="T", object_id=ticket.pk).select_related("form").order_by("sort", "pk"):
        values = {v.field_id: v for v in FormEntryValue.objects.filter(entry=entry)}
        rows = []
        for field in directory.form_fields(entry.form_id):
            flags = field.flags or 0
            if not flags & CLIENT_VIEW or flags & EXT_STORED or field.name in ("subject", "priority") \
                    or field.type in ("thread", "file"):
                continue
            info = fields._custom(field, values.get(field.pk), False)
            if field.type == "files" and info["value"]:
                base = f"/api/v1/portal/tickets/{ticket.pk}"
                links = [f'<a href="{f["url"]}">{html.escape(f["name"])}</a>' for f in field_files.with_urls(info, base)["value"]]
                rows.append({"label": info["label"], "html": "<br>".join(links)})
            elif info["display"]:
                shown = str(info["display"])
                rows.append({"label": info["label"], "html": richtext.show(shown) if field.type == "memo" else html.escape(shown)})
        if rows:
            sections.append({"title": content_i18n.form_title(entry.form), "rows": rows})
    return sections


def _avatar(entry, name: str) -> str | None:
    if not switched_on("enable_avatars", "1"):
        return None
    if entry.staff_id and entry.staff:
        # a picture made from the agent's address would name them where names are hidden
        return (picture_url("agent_avatar", "") if switched_on("hide_staff_name") else avatar_url(entry.staff)) or None
    if entry.user_id and entry.user:
        return picture_url("client_avatar", email_of(entry.user)) or None
    return picture_url("client_avatar", name) or None


def _items(who: Visitor, ticket: Ticket) -> list[dict]:
    thread = actions.thread_of(ticket)
    base = f"/api/v1/portal/tickets/{ticket.pk}"
    hide = switched_on("hide_staff_name")
    entries = list(shown().filter(Q(type__in=("M", "R")) | Q(user_id=who.user.pk), thread=thread)
                   .select_related("staff", "user").order_by("pk"))
    attached = attachments_of([e.pk for e in entries])
    items = []
    for e in entries:
        own = attached.get(e.pk, [])
        body = e.body if e.format == "html" else f'<div style="white-space:pre-wrap">{e.body}</div>'
        body = richtext.show(body)
        if "cid:" in body:
            body = show_inline_images(body, own, ticket.pk).replace(f"/api/v1/tickets/{ticket.pk}/attachments/", f"{base}/attachments/")
        name = "Staff" if e.staff_id and hide else (e.poster or "")
        items.append({
            "kind": "entry", "id": e.pk, "type": {"M": "message", "R": "response", "N": "note"}.get(e.type, e.type),
            "who": name, "mine": e.user_id == who.user.pk, "title": e.title or "", "created": e.created,
            "edited": bool(e.flags & 0x2), "html": body, "avatar": _avatar(e, name),
            "files": [{"name": a["name"], "size": a["size"], "url": f"{base}/attachments/{a['id']}"} for a in own if not a["inline"]],
        })
    events = ThreadEvent.objects.filter(thread=thread, event__name__in=EVENTS).select_related("event").order_by("pk")
    agents = {s.pk: actions._poster_name(s) for s in Staff.objects.filter(pk__in=[e.uid for e in events if e.uid_type == "S"])}
    for event in events:
        name = ("Staff" if hide else agents.get(event.uid, "Staff")) if event.uid_type == "S" else event.username
        items.append({"kind": "event", "id": -event.pk, "html": html.escape(f"{EVENTS[event.event.name]} by {name}"),
                      "created": event.timestamp})
    return sorted(items, key=lambda i: i["created"])


def _phone(user) -> str:
    if user is None:
        return ""
    value = FormEntryValue.objects.filter(entry__object_type="U", entry__object_id=user.pk, field__name="phone")\
        .values_list("value", flat=True).first()
    return value or ""


def page_of(who: Visitor, ticket: Ticket) -> dict:
    cdata = TicketCdata.objects.filter(ticket_id=ticket.pk).first()
    edit = [field_files.with_urls(portal_fields.info(f, v), f"/api/v1/portal/tickets/{ticket.pk}")
            for _, f, v in _edit_fields(ticket)] if ticket.user_id == who.user.pk else []
    merged, final = _merged_away(ticket), _closed_for_good(ticket)
    owner = ticket.user
    allowed = [p.strip() for p in core("allowed_filetypes").replace("\n", ",").split(",") if p.strip()]
    return {
        "id": ticket.pk, "number": ticket.number, "subject": (cdata.subject if cdata else "") or "",
        "status": content_i18n.status_name(ticket.status), "state": "closed" if ticket.status.state == "closed" else "open",
        "department": _public_department(ticket), "created": ticket.created,
        "name": owner.name if owner else "", "email": owner.default_email.address if owner and owner.default_email else "",
        "sections": _sections(ticket), "thread": _items(who, ticket),
        "can_reply": not final and not merged, "reopens": ticket.status.state == "closed" and not final,
        "closed_final": final, "merged_into": merged,
        "can_edit": bool(edit), "edit_fields": edit,
        "files": {"max": files.max_size(), "types": allowed}, "rich_text": switched_on("enable_richtext", "1"),
        "phone": _phone(owner),
        "offer_account": who.guest and core("client_registration", "public") in ("public", "auto"),
    }


class TicketPage(PortalView):
    parser_classes = [JSONParser, MultiPartParser]

    def get(self, request, ticket_id: int):
        who, ticket = find(request, ticket_id)
        return Response(page_of(who, ticket))

    @transaction.atomic
    def patch(self, request, ticket_id: int):
        """{fields: {id: value}}: the owner changes the details the forms leave open to users. For an upload field the value
        lists the ids of the files to keep, and multipart `field-<id>` parts add to them."""
        who, ticket = find(request, ticket_id)
        offered = {str(f.pk): (entry, f, current) for entry, f, current in _edit_fields(ticket)}
        if ticket.user_id != who.user.pk or not offered:
            raise Problem(403, "forbidden", "Access Denied. Possibly invalid ticket ID")
        changes = {}
        given = validated(EditInput, request)["fields"]
        if not isinstance(given, dict):
            raise directory.invalid("fields", "Expected an object")
        for key, value in given.items():
            if key not in offered:
                raise directory.invalid(key, "No such field")
            entry, field, current = offered[key]
            old = current.value if current else None
            if field.type == "files":
                added = portal_fields.store_parts(request, field)
                kept = value if isinstance(value, list) else []
                chosen = field_files.choose(field, [*kept, *added], old, tokens=False)
                if portal_fields.required(field) and not chosen:
                    raise directory.invalid(key, say('%s is required', content_i18n.phrase('field.label', field.pk, field.label)))
                if {f["id"] for f in field_files.listed(old)} != {f.pk for f in chosen}:
                    changes[key] = [old, field_files.write(entry, field, chosen)]
                    FormEntry.objects.filter(pk=entry.pk).update(updated=timezone.now())
                continue
            text, value_id = ("", None) if value in ("", None) else fields.convert(field, value)
            if portal_fields.required(field) and not text:
                raise directory.invalid(key, say('%s is required', content_i18n.phrase('field.label', field.pk, field.label)))
            if (old or "") == text and (current.value_id if current else None) == value_id:
                continue
            FormEntryValue.objects.filter(entry=entry, field=field).delete()
            FormEntryValue.objects.create(entry=entry, field=field, value=text, value_id=value_id)
            FormEntry.objects.filter(pk=entry.pk).update(updated=timezone.now())
            if field.name == "subject":
                TicketCdata.objects.filter(ticket_id=ticket.pk).update(subject=text)
            elif field.name == "priority":
                TicketCdata.objects.filter(ticket_id=ticket.pk).update(priority=str(value_id or ""))
            changes[key] = [old, text]
        if changes:
            actions.log_event(ticket, system_actor(), "edited", {"fields": changes}, username=who.user.name,
                              user_id=who.user.pk)
            Ticket.objects.filter(pk=ticket.pk).update(updated=timezone.now())
        return Response(page_of(who, ticket))


class EditInput(serializers.Serializer):
    fields = serializers.JSONField()


class TicketFieldFile(PortalView):
    def get(self, request, ticket_id: int, field_id: int, file_id: int):
        _, ticket = find(request, ticket_id)
        for entry in FormEntry.objects.filter(object_type="T", object_id=ticket.pk):
            field = next((f for f in directory.form_fields(entry.form_id)
                          if f.pk == field_id and f.type == "files" and (f.flags or 0) & CLIENT_VIEW), None)
            if field:
                return field_files.download(entry, field, file_id)
        raise Problem(404, "not-found", "No such attachment")


class TicketPrint(PortalView):
    """GET ?psize=A4: the ticket as a PDF, with what the requester sees."""

    def get(self, request, ticket_id: int):
        _, ticket = find(request, ticket_id)
        paper = request.query_params.get("psize") or core("default_paper_size", "Letter")
        if paper not in exports.PAPERS:
            raise Problem(422, "invalid", say('Use one of: %s.', ', '.join(exports.PAPERS)))
        sections = [(s["title"], [(r["label"], html_to_text(r["html"])) for r in s["rows"]]) for s in _sections(ticket)]
        data = exports.requester_pdf(ticket, paper, _public_department(ticket), sections,
                                     hide_staff=switched_on("hide_staff_name"))
        return exports.download(f"Ticket-{exports.safe_name(ticket.number)}.pdf", "application/pdf", data)


class ReplyInput(serializers.Serializer):
    html = serializers.CharField(required=False, allow_blank=True, default="", max_length=200_000)
    text = serializers.CharField(required=False, allow_blank=True, default="", max_length=100_000)


def uploads(request) -> list:
    sent = request.FILES.getlist("file")
    if len(sent) > 20:
        raise Problem(422, "invalid", "Send at most 20 files")
    for upload in sent:
        if upload.size > files.max_size():
            raise Problem(413, "too-large", say('%s is too large (the limit is %s bytes)', upload.name, files.max_size()))
    return sent


class Replies(PortalView):
    """POST (JSON, or multipart with `file` parts): a message, which reopens a closed ticket where that is allowed."""

    parser_classes = [JSONParser, MultiPartParser]

    def post(self, request, ticket_id: int):
        who, ticket = find(request, ticket_id)
        if _closed_for_good(ticket):
            raise Problem(403, "closed", "This ticket is marked as closed and cannot be reopened.")
        if merged := _merged_away(ticket):
            raise Problem(403, "merged", "This ticket is merged into another ticket. Please reply there.", merged_into=merged)
        data = validated(ReplyInput, request)
        sent = uploads(request)
        rich = bool(data["html"]) and switched_on("enable_richtext", "1")
        body = richtext.clean(data["html"]) if rich else actions.plain_body(data["text"])
        if (richtext.is_blank(body) if rich else not body) and not sent:
            raise Problem(422, "invalid", "Message cannot be empty.", errors={"message": ["Message required"]})
        sender = {"kind": "owner" if ticket.user_id == who.user.pk else "collab", "user": who.user}
        incoming = Incoming(name=who.user.name, email=who.user.default_email.address if who.user.default_email else "",
                            body=body, html=rich)
        with transaction.atomic(), webhooks.held():
            stored = [files.store(u.name, u.read(), u.content_type) for u in sent]
            result = intake.post(ticket, None, sender, False, incoming, None, source="Web",
                                 ip=request.META.get("REMOTE_ADDR", ""))
            files.attach(result.entry.pk, stored)
            if stored:
                Ticket.objects.filter(pk=ticket.pk).update(updated=timezone.now())
        who, ticket = find(request, ticket_id)
        return Response(page_of(who, ticket), status=status.HTTP_201_CREATED)


class TicketAttachment(PortalView):
    def get(self, request, ticket_id: int, attachment_id: int):
        who, ticket = find(request, ticket_id)
        att = Attachment.objects.filter(pk=attachment_id, type=files.ENTRY).select_related("file").first()
        visible = shown().filter(Q(type__in=("M", "R")) | Q(user_id=who.user.pk), thread=actions.thread_of(ticket))
        if att is None or not visible.filter(pk=att.object_id).exists():
            raise Problem(404, "not-found", "No such attachment")
        response = HttpResponse(files.content(att.file), content_type=att.file.type or "application/octet-stream")
        response["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(att.name or att.file.name)
        if att.inline and att.file.type in files.INLINE_IMAGES:
            response["Content-Disposition"] = "inline"
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "sandbox"
        return response
