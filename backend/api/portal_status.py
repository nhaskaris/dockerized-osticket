"""The public system status page: overview, one issue, subscriptions by e-mail and the monitoring heartbeat."""

import re
import secrets
from datetime import timedelta

from django.db.models import Max
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Issue, IssueService, IssueSubscriber, IssueUpdate, Service

from . import issues
from .admin_common import validated
from .mail.system import base_url
from .portal import PortalView
from .portal_account import Limit
from .problems import Problem
from .users import clean_email

TOKEN = re.compile(r"^[0-9a-f]{32}$")
RANK = {"info": 1, "minor": 2, "major": 3, "critical": 4}
HEALTH_DAYS = 90
RESEND_AFTER = timedelta(minutes=10)


def _public() -> None:
    if not issues.is_public():
        raise Problem(404, "not-found", "Page not found")


def _services_of(ids: list[int]) -> dict[int, list[str]]:
    names = dict(Service.objects.values_list("pk", "name"))
    out: dict[int, list[str]] = {}
    for issue_id, service_id in IssueService.objects.filter(issue_id__in=ids).values_list("issue_id", "service_id"):
        if service_id in names:
            out.setdefault(issue_id, []).append(names[service_id])
    return out


def _rows(found: list[Issue]) -> list[dict]:
    ids = [i.pk for i in found]
    services = _services_of(ids)
    latest: dict[int, IssueUpdate] = {}
    for update in IssueUpdate.objects.filter(issue_id__in=ids, is_public=1).order_by("created", "pk"):
        latest[update.issue_id] = update
    return [{
        "id": i.pk, "title": i.title, "stage": i.stage, "stage_label": issues.STAGES.get(i.stage, i.stage),
        "severity": i.severity, "severity_label": issues.SEVERITIES.get(i.severity, i.severity),
        "services": sorted(services.get(i.pk, [])), "update": latest[i.pk].body if i.pk in latest else "",
        "updated": latest[i.pk].created if i.pk in latest else None, "resolved": i.resolved,
    } for i in found]


def daily_health() -> list[dict]:
    """The worst severity of each of the last 90 days, oldest first."""
    today = timezone.localdate()
    days = [today - timedelta(days=n) for n in range(HEALTH_DAYS - 1, -1, -1)]
    levels = dict.fromkeys(days, 0)
    for severity, created, resolved in Issue.objects.values_list("severity", "created", "resolved"):
        first = timezone.localtime(created).date()
        last = timezone.localtime(resolved).date() if resolved else today
        for day in days:
            if first <= day <= last:
                levels[day] = max(levels[day], RANK.get(severity, 1))
    return [{"day": day.isoformat(), "level": levels[day]} for day in days]


class Status(PortalView):
    def get(self, request):
        _public()
        if wanted := request.query_params.get("id", ""):
            return Response(self._issue(wanted))
        active = list(Issue.objects.exclude(stage="resolved").order_by("-updated"))
        chosen = request.query_params.get("range")
        chosen = chosen if chosen in ("7", "30", "all") else "30"
        past = Issue.objects.filter(stage="resolved").order_by("-resolved")
        if chosen != "all":
            past = past.filter(resolved__gte=timezone.now() - timedelta(days=int(chosen)))
        linked = IssueService.objects.filter(issue_id__in=[i.pk for i in active]).values_list("service_id", "issue_id")
        by_id = {i.pk: i for i in active}
        services = []
        for service in Service.objects.order_by("sort", "name"):
            mine = [by_id[i] for s, i in linked if s == service.pk]
            services.append({
                "id": service.pk, "name": service.name, "description": service.description, "state": service.state,
                "state_label": issues.STATES.get(service.state, service.state),
                "issues": [{"id": i.pk, "title": i.title, "stage": i.stage, "stage_label": issues.STAGES.get(i.stage, i.stage)}
                           for i in sorted(mine, key=lambda i: i.updated, reverse=True)],
            })
        overall = issues.overall()
        if active and overall == "operational":
            overall = "degraded"  # an open issue always counts as at least "experiencing issues"
        stamps = [Issue.objects.aggregate(m=Max("updated"))["m"], Service.objects.aggregate(m=Max("updated"))["m"]]
        return Response({
            "overall": overall, "range": chosen, "updated": max((s for s in stamps if s), default=None),
            "health": daily_health(), "services": services, "active": _rows(active), "history": _rows(list(past[:200])),
        })

    def _issue(self, wanted: str) -> dict:
        issue = Issue.objects.filter(pk=wanted).first() if wanted.isdigit() else None
        if issue is None:
            raise Problem(404, "not-found", "That issue does not exist.")
        updates = IssueUpdate.objects.filter(issue_id=issue.pk, is_public=1).order_by("created", "pk")
        return {
            "issue": {**_rows([issue])[0], "created": issue.created},
            "updates": [{"stage": u.stage or "", "stage_label": issues.STAGES.get(u.stage, ""), "body": u.body,
                         "created": u.created} for u in updates],
            "can_subscribe": issue.stage != "resolved",
        }


class Challenge(PortalView):
    """The bot check of the subscribe form came from a plugin; there is none here yet."""

    def get(self, request):
        _public()
        return Response({"challenge": ""})


class SubscribeInput(serializers.Serializer):
    email = serializers.CharField(max_length=255)
    issue_id = serializers.IntegerField(required=False, min_value=0, default=0)
    services = serializers.ListField(child=serializers.IntegerField(), required=False, default=list, max_length=100)


class Subscriptions(PortalView):
    """POST: double opt-in. The answer never says whether the address is already known."""

    def post(self, request):
        _public()
        data = validated(SubscribeInput, request)
        email = clean_email(data["email"]).lower()
        limit = Limit(request, "status-subscribe")
        limit.check()
        limit.strike()
        names = dict(Service.objects.values_list("pk", "name"))
        if data["issue_id"]:
            issue = Issue.objects.filter(pk=data["issue_id"]).first()
            if issue is None:
                raise Problem(404, "not-found", "That issue does not exist.")
            targets = [(issue.pk, 0, issue.title)]
        else:
            targets = [(0, s, names[s]) for s in dict.fromkeys(data["services"]) if s in names]
            targets = targets or [(0, 0, "all system status updates")]
        self._ask(email, targets)
        return Response({"message": "Almost done. If that address is valid we have sent a message with a link to confirm "
                                    "your subscription."}, status=status.HTTP_202_ACCEPTED)

    def _ask(self, email: str, targets: list[tuple[int, int, str]]) -> None:
        pending = []
        for issue_id, service_id, name in targets:
            row = IssueSubscriber.objects.filter(email=email, issue_id=issue_id, service_id=service_id).first()
            if row and row.confirmed:
                continue
            if row and row.created > timezone.now() - RESEND_AFTER:
                return  # a confirmation was just sent
            pending.append((issue_id, service_id, name, row))
        if not pending:
            return
        token = secrets.token_hex(16)
        for issue_id, service_id, _, row in pending:
            if row:
                IssueSubscriber.objects.filter(pk=row.pk).update(token=token, created=timezone.now())
            else:
                IssueSubscriber.objects.create(email=email, issue_id=issue_id or None, service_id=service_id or None,
                                               token=token, confirmed=0, created=timezone.now())
        about = ", ".join(name for _, _, name, _ in pending)
        issues.send_mail(email, "Confirm your status subscription",
                         f"Please confirm that you want email updates about: {about}\n\n"
                         f"Confirm: {base_url()}/status.php?a=confirm&t={token}\n\n"
                         "If you did not ask for this you can ignore this message.")


class Subscription(PortalView):
    """The links of the mails. PUT confirms; DELETE unsubscribes, also while the status page is switched off."""

    def put(self, request, token: str):
        _public()
        if not TOKEN.match(token) or not IssueSubscriber.objects.filter(token=token).exists():
            raise Problem(404, "invalid-token", "This confirmation link is not valid.")
        IssueSubscriber.objects.filter(token=token).update(confirmed=1)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def delete(self, request, token: str):
        if not TOKEN.match(token) or not IssueSubscriber.objects.filter(token=token).delete()[0]:
            raise Problem(404, "invalid-token", "This link is no longer valid. You may already be unsubscribed.")
        return Response(status=status.HTTP_204_NO_CONTENT)


class Heartbeat(APIView):
    """A monitored system calls this; the secret is the token in the address. No session, so no CSRF."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request, token: str):
        found = TOKEN.match(token) and Service.objects.filter(check_type="heartbeat", check_token=token) \
            .update(last_beat=timezone.now())
        return HttpResponse("ok\n" if found else "unknown token\n", status=200 if found else 404, content_type="text/plain")

    post = get
