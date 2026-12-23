from urllib.parse import quote

from django.db import transaction
from django.http import HttpResponse
from rest_framework import serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import (
    Attachment,
    CannedResponse,
    Department,
    FormField,
    HelpTopic,
    ThreadEntry,
    Ticket,
    TicketCdata,
    TicketPriority,
    TicketStatus,
    User,
)

from . import actions, banlist, content_i18n, create, field_files, fields, files, from_entry, merge, relations
from . import permissions as perm
from .clientip import client_ip
from .i18n import N_
from .i18n.current import say, tr
from .mail import notices
from .mail.render import NameValue, render
from .mail.text import html_to_text
from .permissions import ticket_permissions
from .problems import Problem
from .profile import viewable_signature
from .views import (
    TicketDetail,
    TicketList,
    attachments_of,
    can_payload,
    priorities,
    screen_entry,
    ticket_payload,
    visible_queryset,
)

MAX_BULK = 200


def visible_ticket(staff, ticket_id: int) -> Ticket:
    ticket = visible_queryset(staff).filter(pk=ticket_id).first()
    if ticket is None:
        raise Problem(404, "not-found", "No such ticket")
    return ticket


def fresh(staff, ticket_id: int) -> dict:
    ticket = visible_queryset(staff).filter(pk=ticket_id).first() or Ticket.objects.get(pk=ticket_id)
    out = ticket_payload(ticket, priorities())
    out["can"] = can_payload(staff, ticket)
    return out


class AssigneeField(serializers.Serializer):
    staff = serializers.IntegerField(min_value=1, required=False)
    team = serializers.IntegerField(min_value=1, required=False)

    def validate(self, attrs):
        if len(attrs) != 1:
            raise serializers.ValidationError("Give either staff or team.")
        return attrs


class ChangeInput(serializers.Serializer):
    status = serializers.IntegerField(min_value=1, required=False)
    assignee = AssigneeField(required=False, allow_null=True)
    is_answered = serializers.BooleanField(required=False)
    is_overdue = serializers.BooleanField(required=False)
    comments = serializers.CharField(required=False, allow_blank=True, default="", max_length=60000, trim_whitespace=False)

    def validate(self, attrs):
        if attrs.get("is_overdue") is False:
            raise serializers.ValidationError({"is_overdue": ["Only true is accepted: a ticket stops being overdue when it is closed."]})
        if not any(key != "comments" for key in attrs):
            raise serializers.ValidationError("Nothing to change.")
        return attrs


def apply_changes(ticket: Ticket, changes: dict, staff, ip: str = "") -> None:
    permissions = ticket_permissions(staff, ticket)
    with transaction.atomic():
        if "status" in changes:
            new = TicketStatus.objects.filter(pk=changes["status"]).first()
            if new is None:
                raise Problem(422, "invalid-status", "Unknown status")
            actions.set_status(ticket, new, staff, permissions)
        if "assignee" in changes:
            permissions = ticket_permissions(staff, ticket)
            who = changes["assignee"]
            if who is None:
                if not actions.is_manager(staff, ticket):
                    actions.require(permissions, perm.RELEASE)
                actions.unassign(ticket)
            else:
                kind, who_id = next(iter(who.items()))
                actions.assign(ticket, kind, who_id, staff, permissions, comments=changes.get("comments", ""), ip=ip)
        if "is_answered" in changes:
            actions.set_answered(ticket, changes["is_answered"], staff, ticket_permissions(staff, ticket))
        if changes.get("is_overdue"):
            actions.mark_overdue(ticket, staff)


class TicketChange(APIView):
    def patch(self, request, ticket_id: int):
        data = ChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        apply_changes(ticket, data.validated_data, staff, client_ip(request))
        return Response(fresh(staff, ticket_id))


class BulkInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=MAX_BULK)
    status = serializers.IntegerField(min_value=1, required=False)
    assignee = AssigneeField(required=False, allow_null=True)
    department = serializers.IntegerField(min_value=1, required=False)
    refer = serializers.BooleanField(required=False, default=False)
    comments = serializers.CharField(allow_blank=True, required=False, default="", max_length=60000, trim_whitespace=False)
    delete = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if not ({"status", "assignee", "department"} & attrs.keys() or attrs.get("delete")):
            raise serializers.ValidationError("Give status, assignee, department or delete.")
        return attrs


class TicketBulk(APIView):
    def post(self, request):
        data = BulkInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        changes = {k: v for k, v in data.validated_data.items() if k in ("status", "assignee")}
        dept = None
        if wanted := data.validated_data.get("department"):
            dept = Department.objects.filter(pk=wanted).first()
            if dept is None:
                raise Problem(422, "invalid", "Department selection required",
                              errors={"department": ["Department selection required"]})
        done, failed = 0, []
        for ticket_id in dict.fromkeys(data.validated_data["ids"]):
            ticket = visible_queryset(staff).filter(pk=ticket_id).first()
            if ticket is None:
                failed.append({"id": ticket_id, "number": "", "detail": tr("No such ticket")})
                continue
            try:
                if data.validated_data["delete"]:
                    actions.delete_ticket(ticket, staff, ticket_permissions(staff, ticket))
                else:
                    if dept:
                        actions.transfer(ticket, dept, data.validated_data["comments"], data.validated_data["refer"], staff,
                                         ticket_permissions(staff, ticket), client_ip(request))
                    if changes:
                        apply_changes(ticket, changes, staff, client_ip(request))
                done += 1
            except Problem as problem:
                failed.append({"id": ticket_id, "number": ticket.number or "", "detail": str(problem.detail)})
        return Response({"done": done, "failed": failed})


class EntryInput(serializers.Serializer):
    type = serializers.ChoiceField(choices=["response", "note"])
    body = serializers.CharField(allow_blank=True, max_length=60000, trim_whitespace=False)
    title = serializers.CharField(allow_blank=True, required=False, max_length=255, default="")
    status = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    reply_to = serializers.ChoiceField(choices=["all", "user", "none"], required=False, default="all")
    signature = serializers.ChoiceField(choices=["none", "mine", "dept"], required=False, default="none")
    format = serializers.ChoiceField(choices=["text", "html"], required=False, default="text")
    attachments = serializers.ListField(child=serializers.CharField(max_length=120), required=False, default=list, max_length=20)


class TicketEntries(APIView):
    def post(self, request, ticket_id: int):
        data = EntryInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        new_status = None
        if (wanted := data.validated_data["status"]) is not None:
            new_status = TicketStatus.objects.filter(pk=wanted).first()
            if new_status is None:
                raise Problem(422, "invalid-status", "Unknown status")
        kind = "response" if data.validated_data["type"] == "response" else "note"
        uploads = files.by_tokens(data.validated_data["attachments"])
        entry = actions.post_entry(
            ticket, kind, data.validated_data["body"], data.validated_data["title"], new_status, staff,
            ticket_permissions(staff, ticket), client_ip(request), fmt=data.validated_data["format"], files=uploads,
            reply_to=data.validated_data["reply_to"])
        entry = ThreadEntry.objects.select_related("staff", "user", "thread").get(pk=entry.pk)
        mailed = None
        if kind == "response" and data.validated_data["reply_to"] != "none":
            ticket = visible_ticket(staff, ticket_id)
            mailed = notices.send_reply(ticket, entry, staff, signature=data.validated_data["signature"],
                                        reply_to=data.validated_data["reply_to"])
        response = Response({"entry": screen_entry(entry, attachments_of([entry.pk]).get(entry.pk, []), ticket_id) | {"editable": True},
                             "ticket": fresh(staff, ticket_id),
                             "mail": {"sent": mailed}},
                            status=status.HTTP_201_CREATED)
        response["Location"] = f"/api/v1/tickets/{ticket_id}"
        return response


class Uploads(APIView):
    parser_classes = [MultiPartParser]

    def post(self, request):
        sent = request.FILES.getlist("file")
        if not sent or len(sent) > 20:
            raise Problem(422, "invalid", "Send between 1 and 20 files in the field \"file\"")
        out = []
        with transaction.atomic():
            for upload in sent:
                if upload.size > files.max_size():
                    raise Problem(413, "too-large", say('%s is too large (the limit is %s bytes)', upload.name, files.max_size()))
                stored = files.store(upload.name, upload.read(), upload.content_type)
                out.append({"token": files.token(stored), "name": stored.name, "size": stored.size, "type": stored.type})
        return Response({"results": out}, status=status.HTTP_201_CREATED)


class AttachmentDownload(APIView):
    def get(self, request, ticket_id: int, attachment_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        att = Attachment.objects.filter(pk=attachment_id, type=files.ENTRY).select_related("file").first()
        thread = actions.thread_of(ticket)
        if att is None or not ThreadEntry.objects.filter(pk=att.object_id, thread=thread).exists():
            raise Problem(404, "not-found", "No such attachment")
        name = att.name or att.file.name
        response = HttpResponse(files.content(att.file), content_type=att.file.type or "application/octet-stream")
        response["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(name)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "sandbox"
        return response


class TicketOptions(APIView):
    def get(self, request, ticket_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        permissions = ticket_permissions(staff, ticket)
        statuses = TicketStatus.objects.filter(state__in=("open", "closed")).order_by("sort", "name")
        agents, teams = [], []
        if perm.ASSIGN in permissions and ticket.dept:
            agents = [{"id": a.pk, "name": " ".join(filter(None, [a.firstname, a.lastname])) or a.username}
                      for a in actions.assignable_agents(ticket.dept)]
            teams = [{"id": t.pk, "name": content_i18n.team_name(t)} for t in actions.assignable_teams(ticket.dept)]
        return Response({
            "statuses": [{"id": s.pk, "name": content_i18n.status_name(s), "state": s.state} for s in statuses],
            "agents": agents,
            "teams": teams,
            "can": can_payload(staff, ticket),
        })


class ReplyOptions(APIView):
    def get(self, request, ticket_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        canned = []
        if actions.core_flag("enable_canned_responses", True):
            canned = [{"id": c.pk, "title": c.title}
                      for c in CannedResponse.objects.filter(isenabled=1, dept_id__in=[0, ticket.dept_id]).order_by("title")]
        dept: Department | None = ticket.dept
        mine = viewable_signature((staff.signature or "").strip())
        return Response({
            "rich_text": actions.core_flag("enable_richtext", True),
            "canned": canned,
            "signatures": {"mine": mine, "dept": (dept.signature or "").strip() if dept and dept.ispublic else ""},
            "default_signature": staff.default_signature_type,
        })


class TransferInput(serializers.Serializer):
    department = serializers.IntegerField(min_value=1)
    comments = serializers.CharField(allow_blank=True, required=False, default="", max_length=60000, trim_whitespace=False)
    refer = serializers.BooleanField(required=False, default=False)


class TicketTransfer(APIView):
    def post(self, request, ticket_id: int):
        data = TransferInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        dept = Department.objects.filter(pk=data.validated_data["department"]).first()
        if dept is None:
            raise Problem(422, "invalid", "Department selection required", errors={"department": ["Department selection required"]})
        actions.transfer(ticket, dept, data.validated_data["comments"], data.validated_data["refer"], staff,
                         ticket_permissions(staff, ticket), client_ip(request))
        return Response(fresh(staff, ticket_id))


class TicketDelete(APIView):
    def delete(self, request, ticket_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        actions.delete_ticket(ticket, staff, ticket_permissions(staff, ticket))
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserInput(serializers.Serializer):
    user = serializers.IntegerField(min_value=1)


def known_user(user_id: int) -> User:
    user = User.objects.filter(pk=user_id).select_related("default_email").first()
    if user is None:
        raise Problem(422, "invalid", "Unknown user selected", errors={"user": ["Unknown user selected"]})
    return user


class TicketRequester(APIView):
    def put(self, request, ticket_id: int):
        data = UserInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        actions.change_owner(ticket, known_user(data.validated_data["user"]), staff, ticket_permissions(staff, ticket))
        return Response(fresh(staff, ticket_id))


class TicketCollaborators(APIView):
    def get(self, request, ticket_id: int):
        visible_ticket(request.user.staff, ticket_id)
        return Response({"results": collaborators(ticket_id)})

    def post(self, request, ticket_id: int):
        data = UserInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        actions.add_collaborator(ticket, known_user(data.validated_data["user"]), staff, ticket_permissions(staff, ticket))
        return Response({"results": collaborators(ticket_id)}, status=status.HTTP_201_CREATED)


class TicketCollaborator(APIView):
    def delete(self, request, ticket_id: int, user_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        actions.remove_collaborator(ticket, user_id, staff, ticket_permissions(staff, ticket))
        return Response(status=status.HTTP_204_NO_CONTENT)


def collaborators(ticket_id: int) -> list[dict]:
    from osticket.models import Thread, ThreadCollaborator
    thread = Thread.objects.filter(object_id=ticket_id, object_type__in=("T", "C")).first()
    rows = ThreadCollaborator.objects.filter(thread=thread).select_related("user", "user__default_email") if thread else []
    return [{"user": {"id": c.user_id, "name": c.user.name if c.user else "",
                      "email": c.user.default_email.address if c.user and c.user.default_email else None},
             "active": bool(c.flags & 1)} for c in rows]


class MergeInput(serializers.Serializer):
    mode = serializers.ChoiceField(choices=["combine", "separate", "link"])
    tickets = serializers.ListField(child=serializers.CharField(max_length=20), min_length=0, max_length=50)
    participants = serializers.ChoiceField(choices=["parent", "all"], required=False, default="parent")
    close_children_status = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)


class TicketMerge(APIView):
    def post(self, request, ticket_id: int):
        data = MergeInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        parent = visible_ticket(staff, ticket_id)
        close = None
        if (wanted := data.validated_data["close_children_status"]) is not None:
            close = TicketStatus.objects.filter(pk=wanted, state="closed").first()
            if close is None:
                raise Problem(422, "invalid-status", "Choose a closed status")
        merge.merge(parent, data.validated_data["tickets"], data.validated_data["mode"], data.validated_data["participants"],
                    close, staff, lambda pk: visible_queryset(staff).filter(pk=pk).first())
        return Response(fresh(staff, ticket_id))

    def delete(self, request, ticket_id: int):
        staff = request.user.staff
        merge.unlink(visible_ticket(staff, ticket_id), staff)
        return Response(fresh(staff, ticket_id))


class TicketRelations(APIView):
    def get(self, request, ticket_id: int):
        staff = request.user.staff
        return Response(relations.payload(staff, visible_ticket(staff, ticket_id)))


class TicketItem(TicketDetail, TicketChange, TicketDelete):
    """GET, PATCH and DELETE /tickets/{id}."""


class CannedResponseText(APIView):
    def get(self, request, ticket_id: int, canned_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        canned = CannedResponse.objects.filter(pk=canned_id, isenabled=1, dept_id__in=[0, ticket.dept_id]).first()
        if canned is None or not actions.core_flag("enable_canned_responses", True):
            raise Problem(404, "not-found", "No such premade reply")
        owner = ticket.user
        email = owner.default_email.address if owner and owner.default_email else ""
        cdata = TicketCdata.objects.filter(ticket=ticket).first()
        scope = notices.ticket_scope(ticket, owner, staff, email, ticket.dept, cdata)
        scope["recipient"] = {"name": NameValue(owner.name if owner else "")}
        text = render(canned.response, scope)
        return Response({"html": text, "text": html_to_text(text)})


class FieldValue(serializers.Serializer):
    value = serializers.JSONField(allow_null=True)
    comments = serializers.CharField(required=False, allow_blank=True, default="", max_length=20000)


class TicketFieldFile(APIView):
    def get(self, request, ticket_id: int, field_id: int, file_id: int):
        ticket = visible_ticket(request.user.staff, ticket_id)
        for entry, field, _ in fields._answers(ticket):
            if field.pk == field_id and field.type == "files" and (field.flags or 0) & fields.AGENT_VIEW:
                return field_files.download(entry, field, file_id)
        raise Problem(404, "not-found", "No such attachment")


class TicketFields(APIView):
    def get(self, request, ticket_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        return Response(fields.listing(ticket, staff, ticket_permissions(staff, ticket)))


class TicketField(APIView):
    def patch(self, request, ticket_id: int, key: str):
        data = FieldValue(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        fields.change(ticket, key, data.validated_data["value"], data.validated_data["comments"], staff,
                      ticket_permissions(staff, ticket))
        return Response(fields.listing(Ticket.objects.get(pk=ticket_id), staff, ticket_permissions(staff, ticket)))


class NewTicket(serializers.Serializer):
    user = serializers.IntegerField(min_value=1, required=False)
    name = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    email = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    topic = serializers.IntegerField(min_value=1)
    department = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    source = serializers.CharField(max_length=5, required=False, default="Phone")
    subject = serializers.CharField(max_length=50, trim_whitespace=True)
    text = serializers.CharField(required=False, allow_blank=True, default="", max_length=60000, trim_whitespace=False)
    html = serializers.CharField(required=False, allow_blank=True, default="", max_length=120000, trim_whitespace=False)
    priority = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    assignee = AssigneeField(required=False, allow_null=True, default=None)
    duedate = serializers.DateTimeField(required=False, allow_null=True, default=None)
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=60000)
    response = serializers.CharField(required=False, allow_blank=True, default="", max_length=60000, trim_whitespace=False)
    response_format = serializers.ChoiceField(choices=["text", "html"], required=False, default="text")
    notify = serializers.BooleanField(required=False, default=False)
    signature = serializers.ChoiceField(choices=["none", "mine", "dept"], required=False, default="none")
    fields = serializers.DictField(child=serializers.JSONField(), required=False, default=dict)
    attachments = serializers.ListField(child=serializers.CharField(max_length=120), required=False, default=list, max_length=20)
    from_entry = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)

    def validate(self, attrs):
        if not attrs.get("user") and not attrs.get("email"):
            raise serializers.ValidationError({"email": ["Valid email address is required"]})
        return attrs


class EntrySeed(APIView):
    def get(self, request, entry_id: int):
        return Response(from_entry.seed(request.user.staff, entry_id))


class TicketCollection(TicketList):
    def post(self, request):
        if not request.data.get("topic"):
            raise create._fail("topic", N_("Help topic selection is required"))
        data = NewTicket(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        if not create.can_create(staff):
            raise actions.denied()
        ticket = create.create(staff, data.validated_data, client_ip(request))
        mailed = None
        # Ticket::open(): with *Notify on new staff ticket* on, the requester gets the "ticket.notice" mail (the
        # message and any first reply); otherwise only a reply the agent asked to send is mailed.
        if data.validated_data["notify"]:
            current = visible_ticket(staff, ticket.pk)
            first = ThreadEntry.objects.select_related("staff", "user", "thread").get(pk=ticket.first_message.pk)
            reply = (ThreadEntry.objects.select_related("staff", "user", "thread").get(pk=ticket.reply_entry.pk)
                     if ticket.reply_entry is not None else None)
            if notices.config("ticket_notice_active", "0") not in ("0", ""):
                mailed = notices.send_new_ticket_notice(current, first, reply, staff, signature=data.validated_data["signature"])
            elif reply is not None:
                mailed = notices.send_reply(current, reply, staff, signature=data.validated_data["signature"], reply_to="all")
        body = fresh(staff, ticket.pk)
        body["mail"] = {"sent": mailed}
        response = Response(body, status=status.HTTP_201_CREATED)
        response["Location"] = f"/api/v1/tickets/{ticket.pk}"
        return response


class CreateOptions(APIView):
    def get(self, request):
        staff = request.user.staff
        if not create.can_create(staff):
            raise actions.denied()
        topics = [{"id": t.pk, "name": content_i18n.topic_name(t)} for t in HelpTopic.objects.order_by("topic")
                  if (t.flags or 0) & create.TOPIC_ACTIVE]
        return Response({
            "topics": topics,
            "priorities": [{"id": p.pk, "name": content_i18n.priority_name(p)} for p in TicketPriority.objects.order_by("priority_urgency")],
            "sources": [{"key": k, "name": n} for k, n in Ticket.SOURCES],
            "departments": [{"id": d.pk, "name": content_i18n.dept_name(d)} for d in Department.objects.order_by("name") if not d.flags & actions.DEPT_ARCHIVED],
            "defaults": {"topic": int(actions.core_config("default_topic_id", 0) or 0) or None,
                         "priority": int(actions.core_config("default_priority_id", 2) or 2), "source": "Phone"},
            "rich_text": actions.core_flag("enable_richtext", True),
            "can_assign": any(perm.ASSIGN in actions_perms for actions_perms in create.all_role_perms(staff)),
        })


class TopicForm(APIView):
    def get(self, request, topic_id: int):
        staff = request.user.staff
        if not create.can_create(staff):
            raise actions.denied()
        topic = HelpTopic.objects.filter(pk=topic_id).first()
        if topic is None:
            raise Problem(404, "not-found", "No such help topic")
        groups = []
        ticket_form = create.Form.objects.filter(type="T").order_by("pk").first()
        forms = ([ticket_form] if ticket_form else []) + create.topic_forms(topic)
        for form in forms:
            rows = []
            for field in FormField.objects.filter(form=form).order_by("sort", "pk"):
                flags = field.flags or 0
                if (form.type == "T" and field.name in ("email", "name", "subject", "message", "priority")) or field.type in ("thread", "file"):
                    continue
                if not flags & fields.AGENT_VIEW or flags & fields.EXT_STORED or not (flags & fields.AGENT_EDIT):
                    continue
                if field.type not in fields.KINDS and field.type != "files":
                    continue
                info = fields._custom(field, None, True)
                info["editable"] = True
                rows.append(info)
            if rows:
                groups.append({"title": content_i18n.form_title(form), "fields": rows})
        return Response({"groups": groups})


class TicketBan(APIView):
    def _address(self, request, ticket_id: int) -> str:
        staff = request.user.staff
        if not create._staff_perm(staff, "emails.banlist"):
            raise actions.denied()
        ticket = visible_ticket(staff, ticket_id)
        owner = ticket.user
        return owner.default_email.address if owner and owner.default_email else ""

    def put(self, request, ticket_id: int):
        address = self._address(request, ticket_id)
        if not address:
            raise Problem(422, "invalid", "This ticket has no e-mail address")
        if banlist.includes(address):
            raise Problem(409, "already-banned", "Email already in banlist")
        banlist.add(address)
        return Response({"banned": True})

    def delete(self, request, ticket_id: int):
        if not banlist.remove(self._address(request, ticket_id)):
            raise Problem(409, "not-banned", "Email is not in the banlist")
        return Response({"banned": False})
