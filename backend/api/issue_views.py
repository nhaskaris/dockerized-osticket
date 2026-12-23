"""The Issues screens (scp/app-api.php, `issue*` routes)."""

import re
import secrets

from django.db import transaction
from django.db.models import Count, Max, Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Issue, IssueService, IssueSubscriber, IssueUpdate, Service, Staff

from . import admin_settings, issues
from .admin_common import full_name, validated
from .admin_manage import choices
from .directory import invalid
from .i18n.current import say
from .mail.system import base_url
from .problems import Problem


def require_admin(request) -> None:
    if not request.user.staff.isadmin:
        raise Problem(403, "forbidden", "Access Denied")


def names(ids) -> dict[int, str]:
    return {s.pk: full_name(s) for s in Staff.objects.filter(pk__in=[i for i in ids if i])}


def author(found: dict[int, str], staff_id: int | None) -> str:
    return found.get(staff_id, "Agent") if staff_id else "System"


def find(issue_id: int) -> Issue:
    issue = Issue.objects.filter(pk=issue_id).first()
    if issue is None:
        raise Problem(404, "not-found", "Unknown or invalid issue")
    return issue


def services_of(issue_ids) -> dict[int, list[dict]]:
    links: dict[int, set[int]] = {}
    for issue_id, service_id in IssueService.objects.filter(issue_id__in=list(issue_ids)).values_list("issue_id", "service_id"):
        links.setdefault(issue_id, set()).add(service_id)
    ordered = list(Service.objects.order_by("sort", "name").values("id", "name"))
    return {pk: [s for s in ordered if s["id"] in wanted] for pk, wanted in links.items()}


def row(issue: Issue, services: dict) -> dict:
    return {"id": issue.pk, "title": issue.title, "severity": issue.severity, "stage": issue.stage,
            "services": services.get(issue.pk, []), "updated": issue.updated}


def set_services(issue: Issue, wanted: list[int]) -> None:
    IssueService.objects.filter(issue_id=issue.pk).delete()
    for service_id in Service.objects.filter(pk__in=wanted).values_list("pk", flat=True):
        IssueService.objects.create(issue_id=issue.pk, service_id=service_id)


def add_update(issue: Issue, body: str, public: bool, stage: str, staff) -> None:
    now = timezone.now()
    IssueUpdate.objects.create(issue=issue, staff=staff, body=body, is_public=int(public), stage=stage or None, created=now)
    issue.updated = now
    if stage:
        issue.stage, issue.resolved = stage, now if stage == "resolved" else None
    issue.save(update_fields=["updated", "stage", "resolved"])
    if public:
        issues.notify(issue.pk, f"[{issues.STAGES.get(issue.stage, issue.stage)}] {issue.title}", body)


class IssueInput(serializers.Serializer):
    title = serializers.CharField(required=False, allow_blank=True, max_length=200)
    severity = serializers.ChoiceField(required=False, choices=list(issues.SEVERITIES))
    services = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)
    description = serializers.CharField(required=False, allow_blank=True, max_length=20_000)


class VisibilityInput(serializers.Serializer):
    public = serializers.BooleanField()


class Issues(APIView):
    def get(self, request):
        rows = sorted(Issue.objects.order_by("-updated", "-pk")[:100], key=lambda i: i.stage == "resolved")
        services = services_of([i.pk for i in rows])
        out = {"overall": issues.overall(), "results": [row(i, services) for i in rows],
               "services": list(Service.objects.order_by("sort", "name").values("id", "name")),
               "options": {"severity": choices(issues.SEVERITIES.items()), "stage": choices(issues.STAGES.items())}}
        if request.user.staff.isadmin:
            counts = IssueSubscriber.objects.aggregate(
                yes=Count("pk", filter=Q(confirmed=1)), no=Count("pk", filter=Q(confirmed=0)),
                mails=Count("email", filter=Q(confirmed=1), distinct=True))
            counts = {"confirmed": counts["yes"], "pending": counts["no"], "addresses": counts["mails"]}
            note = issues.last_mail()
            out |= {"public": issues.is_public(), "subscribers": counts,
                    "last_mail": {"ok": bool(note.get("ok")), "time": note["time"], "error": note.get("error", "")}
                    if note.get("time") else None}
        return Response(out)

    @transaction.atomic
    def post(self, request):
        data = validated(IssueInput, request)
        title, description = data.get("title", "").strip(), data.get("description", "").strip()
        if not title:
            raise invalid("title", "A title is required")
        services = data.get("services", [])
        if Service.objects.exists() and not Service.objects.filter(pk__in=services).exists():
            raise invalid("services", "Choose the system this issue affects")
        now, staff = timezone.now(), request.user.staff
        issue = Issue.objects.create(title=title, description=description, severity=data.get("severity", "minor"),
                                     stage="investigating", staff=staff, created=now, updated=now, resolved=None)
        set_services(issue, services)
        if description:
            add_update(issue, description, True, "investigating", staff)
        else:
            issues.notify(issue.pk, f"New issue: {title}", "")
        response = Response({"id": issue.pk}, status=201)
        response["Location"] = f"/api/v1/issues/{issue.pk}"
        return response

    def patch(self, request):
        """Whether end users see the public status page."""
        require_admin(request)
        public = validated(VisibilityInput, request)["public"]
        admin_settings.write({"status_public": "yes" if public else "no"})
        return Response({"public": public})


class IssueItem(APIView):
    def get(self, request, issue_id: int):
        issue, staff = find(issue_id), request.user.staff
        updates = list(IssueUpdate.objects.filter(issue_id=issue.pk).order_by("-created", "-pk"))
        found = names([issue.staff_id, *(u.staff_id for u in updates)])
        out = row(issue, services_of([issue.pk])) | {
            "description": issue.description or "", "created": issue.created, "resolved": issue.resolved,
            "by": author(found, issue.staff_id), "can_edit": bool(staff.isadmin or issue.staff_id == staff.pk),
            "updates": [{"id": u.pk, "staff": author(found, u.staff_id), "created": u.created, "stage": u.stage,
                         "public": bool(u.is_public), "body": u.body,
                         "can_edit": bool(staff.isadmin or u.staff_id == staff.pk)} for u in updates]}
        return Response(out)

    @transaction.atomic
    def patch(self, request, issue_id: int):
        issue, staff = find(issue_id), request.user.staff
        if not (staff.isadmin or issue.staff_id == staff.pk):
            raise Problem(403, "forbidden", "Access Denied")
        data = validated(IssueInput, request)
        title = data.get("title", issue.title).strip()
        if not title:
            raise invalid("title", "A title is required")
        issue.title, issue.severity, issue.updated = title, data.get("severity", issue.severity), timezone.now()
        issue.save(update_fields=["title", "severity", "updated"])
        if "services" in data:
            set_services(issue, data["services"])
        return self.get(request, issue_id)

    @transaction.atomic
    def delete(self, request, issue_id: int):
        require_admin(request)
        issue = find(issue_id)
        for model in (IssueUpdate, IssueService, IssueSubscriber):
            model.objects.filter(issue_id=issue.pk).delete()
        issue.delete()
        return Response(status=204)


class UpdateInput(serializers.Serializer):
    body = serializers.CharField(required=False, allow_blank=True, max_length=20_000)
    is_public = serializers.BooleanField(required=False, default=False)
    stage = serializers.ChoiceField(required=False, allow_blank=True, choices=list(issues.STAGES))


class Updates(APIView):
    @transaction.atomic
    def post(self, request, issue_id: int):
        issue = find(issue_id)
        data = validated(UpdateInput, request)
        body, stage = data.get("body", "").strip(), data.get("stage", "")
        if not body and (not stage or stage == issue.stage):
            raise invalid("body", "Write an update or change the status")
        add_update(issue, body or f"Status changed to {issues.STAGES[stage]}", data["is_public"], stage, request.user.staff)
        return Response(status=201)


class UpdateItem(APIView):
    def find(self, request, issue_id: int, update_id: int) -> IssueUpdate:
        update = IssueUpdate.objects.filter(pk=update_id, issue_id=issue_id).first()
        if update is None:
            raise Problem(404, "not-found", "No such update")
        if not (request.user.staff.isadmin or update.staff_id == request.user.staff.pk):
            raise Problem(403, "forbidden", "Access Denied")
        return update

    def patch(self, request, issue_id: int, update_id: int):
        """Fix the wording or visibility; no mail is sent for edits."""
        update = self.find(request, issue_id, update_id)
        data = validated(UpdateInput, request)
        body = data.get("body", update.body).strip()
        if not body:
            raise invalid("body", "The update cannot be empty")
        update.body = body
        if "is_public" in request.data:
            update.is_public = int(data["is_public"])
        update.save(update_fields=["body", "is_public"])
        return Response(status=204)

    @transaction.atomic
    def delete(self, request, issue_id: int, update_id: int):
        """The issue goes back to the stage the remaining updates give it."""
        self.find(request, issue_id, update_id).delete()
        issue = find(issue_id)
        last = IssueUpdate.objects.filter(issue_id=issue.pk).exclude(stage=None).order_by("-created", "-pk").first()
        issue.stage = last.stage if last else "investigating"
        issue.resolved = last.created if issue.stage == "resolved" else None
        issue.updated = timezone.now()
        issue.save(update_fields=["stage", "resolved", "updated"])
        return Response(status=204)


class NotificationTest(APIView):
    def post(self, request, issue_id: int | None = None):
        require_admin(request)
        if issue_id is not None:
            find(issue_id)
        address = request.user.staff.email
        if not issues.send_mail(address, "Test: status notifications",
                                "This is a test of the status page email notifications. If you can read it, subscribers "
                                "can be emailed too."):
            raise Problem(502, "mail-failed", say('The test email could not be sent: %s', issues.last_mail().get('error', '')))
        return Response({"message": say('A test email was handed to the mail system for %s. Check that inbox (and spam).', address)})


# ---- services ------------------------------------------------------------------------------------------------

def service_row(s: Service, admin: bool) -> dict:
    # where a check connects to and what it expects is for administrators; other agents see only the result
    beat = f"{base_url()}/status.php?a=beat&t={s.check_token}" if s.check_type == "heartbeat" and s.check_token else ""
    return {"id": s.pk, "name": s.name, "description": s.description, "state": s.state,
            "check": {"type": s.check_type, "target": s.check_target if admin else "",
                      "expect": s.check_expect if admin else "", "auto": bool(s.check_auto),
                      "ok": None if s.check_ok is None else bool(s.check_ok), "message": s.check_msg if admin else "",
                      "last": s.check_last, "down_by_check": bool(s.check_auto and s.auto_state),
                      "beat_url": beat if admin else ""}}


class CheckInput(serializers.Serializer):
    type = serializers.ChoiceField(choices=list(issues.CHECK_TYPES), allow_blank=True)
    target = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    expect = serializers.CharField(required=False, allow_blank=True, max_length=16, default="")
    auto = serializers.BooleanField(required=False, default=False)


class ServiceInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=120)
    description = serializers.CharField(required=False, allow_blank=True, max_length=255)
    state = serializers.ChoiceField(required=False, choices=list(issues.STATES))
    move = serializers.ChoiceField(required=False, choices=["up", "down"])
    check = CheckInput(required=False)
    run_check = serializers.BooleanField(required=False, default=False)


def clean_name(data: dict, keep: Service | None) -> str:
    name = data.get("name", keep.name if keep else "").strip()
    if not name:
        raise invalid("name", "A title is required")
    if Service.objects.filter(name__iexact=name).exclude(pk=keep.pk if keep else None).exists():
        raise invalid("name", "A service with this name exists")
    return name


def apply_check(service: Service, check: dict) -> None:
    kind, target, expect = check["type"], check["target"].strip(), check["expect"].strip()
    if kind == "http":
        if not re.fullmatch(r"https?://[^\s]+", target, re.IGNORECASE):
            raise invalid("check.target", "Give an http(s) address")
        if expect and not re.fullmatch(r"[1-5]\d\d", expect):
            raise invalid("check.expect", "Give a status code such as 200")
    elif kind == "tcp":
        if not re.fullmatch(r"[A-Za-z0-9._:\[\]-]+:\d{1,5}", target) or int(target.rpartition(":")[2]) > 65535:
            raise invalid("check.target", "Give host:port")
    elif kind == "heartbeat":
        minutes = int(expect) if expect.isascii() and expect.isdigit() else 0
        target, expect = "", str(max(1, min(1440, minutes or 10)))
    else:
        target = expect = ""
        service.auto_state = 0
    service.check_type, service.check_target, service.check_expect = kind, target, expect
    service.check_token = (service.check_token or secrets.token_hex(16)) if kind == "heartbeat" else ""
    service.check_auto = int(bool(kind and check["auto"]))
    service.check_ok, service.check_fails, service.check_msg, service.check_last = None, 0, "", None


def move(service_id: int, step: int) -> None:
    ids = list(Service.objects.order_by("sort", "name").values_list("pk", flat=True))
    at = ids.index(service_id)
    if 0 <= at + step < len(ids):
        ids[at], ids[at + step] = ids[at + step], ids[at]
        for position, pk in enumerate(ids, 1):
            Service.objects.filter(pk=pk).update(sort=position)


class Services(APIView):
    def get(self, request):
        admin = bool(request.user.staff.isadmin)
        return Response({"results": [service_row(s, admin) for s in Service.objects.order_by("sort", "name")],
                         "options": {"state": choices(issues.STATES.items()), "check_type": choices(issues.CHECK_TYPES.items())}})

    @transaction.atomic
    def post(self, request):
        require_admin(request)
        data = validated(ServiceInput, request)
        last = Service.objects.aggregate(last=Max("sort"))["last"] or 0
        service = Service.objects.create(
            name=clean_name(data, None), description=data.get("description", "").strip(), state="operational", sort=last + 1,
            updated=timezone.now(), check_type="", check_target="", check_expect="", check_token="", check_auto=0,  # nosec B106
            auto_state=0, check_ok=None, check_fails=0, check_msg="", check_last=None, last_beat=None)
        return Response(service_row(service, True), status=201)


class ServiceItem(APIView):
    def find(self, service_id: int) -> Service:
        service = Service.objects.filter(pk=service_id).first()
        if service is None:
            raise Problem(404, "not-found", "Unknown service")
        return service

    def patch(self, request, service_id: int):
        service, admin = self.find(service_id), bool(request.user.staff.isadmin)
        data = validated(ServiceInput, request)
        # any agent may run a check again; everything else is for administrators
        if set(request.data) - {"run_check"}:
            require_admin(request)
            with transaction.atomic():
                if "name" in data:
                    service.name = clean_name(data, service)
                service.description = data.get("description", service.description).strip()
                if "state" in data:
                    service.state, service.auto_state, service.updated = data["state"], 0, timezone.now()
                if "check" in data:
                    apply_check(service, data["check"])
                service.save()
                if "move" in data:
                    move(service.pk, -1 if data["move"] == "up" else 1)
        if data["run_check"]:
            issues.run_check(self.find(service_id))
        return Response(service_row(self.find(service_id), admin))

    @transaction.atomic
    def delete(self, request, service_id: int):
        require_admin(request)
        service = self.find(service_id)
        IssueService.objects.filter(service_id=service.pk).delete()
        IssueSubscriber.objects.filter(service_id=service.pk).delete()
        service.delete()
        return Response(status=204)
