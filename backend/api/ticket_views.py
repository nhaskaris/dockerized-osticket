"""Ticket actions: change status or assignee, post a reply or an internal note, change many tickets at once."""

from django.db import transaction
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import CannedResponse, Department, ThreadEntry, Ticket, TicketStatus

from . import actions
from . import permissions as perm
from .clientip import client_ip
from .mail import notices
from .permissions import ticket_permissions
from .problems import Problem
from .views import TicketDetail, can_payload, entry_payload, priorities, ticket_payload, visible_queryset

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

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Nothing to change.")
        return attrs


def apply_changes(ticket: Ticket, changes: dict, staff) -> None:
    """The same steps the classic panel takes: status first, then who it is assigned to."""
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
                actions.require(permissions, perm.ASSIGN)
                actions.unassign(ticket)
            else:
                kind, who_id = next(iter(who.items()))
                actions.assign(ticket, kind, who_id, staff, permissions)
        if "is_answered" in changes:
            actions.set_answered(ticket, changes["is_answered"], ticket_permissions(staff, ticket))


class TicketChange(APIView):
    """PATCH /tickets/{id} {status, assignee, is_answered}: returns the ticket as it is afterwards."""

    def patch(self, request, ticket_id: int):
        data = ChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        apply_changes(ticket, data.validated_data, staff)
        return Response(fresh(staff, ticket_id))


class BulkInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=MAX_BULK)
    status = serializers.IntegerField(min_value=1, required=False)
    assignee = AssigneeField(required=False, allow_null=True)

    def validate(self, attrs):
        if not ({"status", "assignee"} & attrs.keys()):
            raise serializers.ValidationError("Give status or assignee.")
        return attrs


class TicketBulk(APIView):
    """POST /tickets/bulk {ids, status | assignee}: every ticket is checked and changed on its own."""

    def post(self, request):
        data = BulkInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        changes = {k: v for k, v in data.validated_data.items() if k != "ids"}
        done, failed = 0, []
        for ticket_id in dict.fromkeys(data.validated_data["ids"]):
            ticket = visible_queryset(staff).filter(pk=ticket_id).first()
            if ticket is None:
                failed.append({"id": ticket_id, "number": "", "detail": "No such ticket"})
                continue
            try:
                apply_changes(ticket, changes, staff)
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


class TicketEntries(APIView):
    """POST /tickets/{id}/entries {type: response|note, body, title?, status?}: plain text only for now."""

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
        entry = actions.post_entry(
            ticket, kind, data.validated_data["body"], data.validated_data["title"], new_status, staff,
            ticket_permissions(staff, ticket), client_ip(request))
        entry = ThreadEntry.objects.select_related("staff", "user", "thread").get(pk=entry.pk)
        mailed = None
        if kind == "response" and data.validated_data["reply_to"] != "none":
            ticket = visible_ticket(staff, ticket_id)  # as it is now: status, assignee and so on
            mailed = notices.send_reply(ticket, entry, staff, signature=data.validated_data["signature"],
                                        reply_to=data.validated_data["reply_to"])
        response = Response({"entry": entry_payload(entry), "ticket": fresh(staff, ticket_id),
                             "mail": {"sent": mailed}},
                            status=status.HTTP_201_CREATED)
        response["Location"] = f"/api/v1/tickets/{ticket_id}"
        return response


class TicketOptions(APIView):
    """GET /tickets/{id}/options: the statuses, agents and teams this ticket allows for the agent."""

    def get(self, request, ticket_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        permissions = ticket_permissions(staff, ticket)
        statuses = TicketStatus.objects.filter(state__in=("open", "closed")).order_by("sort", "name")
        agents, teams = [], []
        if perm.ASSIGN in permissions and ticket.dept:
            agents = [{"id": a.pk, "name": " ".join(filter(None, [a.firstname, a.lastname])) or a.username}
                      for a in actions.assignable_agents(ticket.dept)]
            teams = [{"id": t.pk, "name": t.name} for t in actions.assignable_teams(ticket.dept)]
        return Response({
            "statuses": [{"id": s.pk, "name": s.name, "state": s.state} for s in statuses],
            "agents": agents,
            "teams": teams,
            "can": can_payload(staff, ticket),
        })


class ReplyOptions(APIView):
    """GET /tickets/{id}/reply-options: what the reply box offers."""

    def get(self, request, ticket_id: int):
        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        canned = []
        if actions.core_flag("enable_canned_responses", True):
            canned = [{"id": c.pk, "title": c.title}
                      for c in CannedResponse.objects.filter(isenabled=1, dept_id__in=[0, ticket.dept_id]).order_by("title")]
        dept: Department | None = ticket.dept
        mine = (staff.signature or "").strip()
        return Response({
            "rich_text": actions.core_flag("enable_richtext", True),
            "canned": canned,
            "signatures": {"mine": mine, "dept": (dept.signature or "").strip() if dept and dept.ispublic else ""},
            "default_signature": staff.default_signature_type,
        })


class TicketItem(TicketDetail, TicketChange):
    """GET and PATCH /tickets/{id}."""
