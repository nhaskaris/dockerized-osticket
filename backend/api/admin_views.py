"""/teams, /roles, /departments and /agents for administrators: adminteam*, adminrole*, admindept*, adminagent*."""

import csv

from django.db import transaction
from django.http import HttpResponse
from rest_framework import serializers, status
from rest_framework.response import Response

from osticket.models import Role, Staff, StaffDeptAccess

from . import admin_agents as agents
from . import admin_departments as departments
from . import admin_teams as teams
from .admin_common import AdminView, BulkInput, each, full_name, validated
from .auth import fingerprint
from .directory import invalid
from .exports import delimiter, safe_cell, stamp
from .i18n import N_
from .i18n.current import tr
from .lookups import Departments
from .problems import Problem


def _csv(request, filename: str, rows) -> HttpResponse:
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    response.write("\ufeff")
    writer = csv.writer(response, delimiter=delimiter(request))
    for row in rows:
        writer.writerow([safe_cell(c) for c in row])
    return response


class MemberInput(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    alerts = serializers.BooleanField(required=False, default=False)
    role = serializers.IntegerField(required=False, min_value=1)


class TeamInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    enabled = serializers.BooleanField(required=False)
    alerts = serializers.BooleanField(required=False)
    lead = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    members = MemberInput(required=False, many=True)


class TeamBulk(BulkInput):
    action = serializers.ChoiceField(choices=("enable", "disable", "delete"))


class Teams(AdminView):
    def get(self, request):
        return Response({"results": teams.teams(request.user.staff, request.query_params.get("ordering") or "name")})

    def post(self, request):
        team = teams.save_team(None, validated(TeamInput, request))
        return Response(teams.team_form(team.pk), status=status.HTTP_201_CREATED)


class TeamForm(AdminView):
    def get(self, request):
        return Response(teams.team_form(None))


class TeamDetail(AdminView):
    def get(self, request, team_id: int):
        return Response(teams.team_form(team_id))

    def patch(self, request, team_id: int):
        teams.save_team(teams.find_team(team_id), validated(TeamInput, request))
        return Response(teams.team_form(team_id))


class TeamsBulk(AdminView):
    def post(self, request):
        data = validated(TeamBulk, request)
        if data["action"] == "delete":
            return Response(each(data["ids"], teams.delete_team))
        return Response(each(data["ids"], lambda pk: teams.set_team_enabled(pk, data["action"] == "enable")))


class RoleInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    permissions = serializers.ListField(required=False, child=serializers.CharField(max_length=64), max_length=200)


class RoleBulk(BulkInput):
    action = serializers.ChoiceField(choices=("enable", "disable", "delete"))


class Roles(AdminView):
    def get(self, request):
        staff = request.user.staff
        return Response({"results": [teams.role_row(staff, r) for r in Role.objects.order_by("name")]})

    def post(self, request):
        role = teams.save_role(None, validated(RoleInput, request))
        return Response(teams.role_form(role.pk), status=status.HTTP_201_CREATED)


class RoleForm(AdminView):
    def get(self, request):
        return Response(teams.role_form(None))


class RoleDetail(AdminView):
    def get(self, request, role_id: int):
        return Response(teams.role_form(role_id))

    def patch(self, request, role_id: int):
        teams.save_role(teams.find_role(role_id), validated(RoleInput, request))
        return Response(teams.role_form(role_id))


class RolesBulk(AdminView):
    def post(self, request):
        data = validated(RoleBulk, request)
        if data["action"] == "delete":
            return Response(each(data["ids"], teams.delete_role))
        return Response(each(data["ids"], lambda pk: teams.set_role_enabled(pk, data["action"] == "enable")))


class DepartmentInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    parent = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    status = serializers.ChoiceField(required=False, choices=list(departments.STATUS))
    public = serializers.BooleanField(required=False)
    sla = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    schedule = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    manager = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    email = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    template = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    autoresponse_email = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    assignment = serializers.ChoiceField(required=False, choices=list(departments.ASSIGNMENT))
    disable_auto_claim = serializers.BooleanField(required=False)
    disable_reopen_auto_assign = serializers.BooleanField(required=False)
    ticket_auto_response = serializers.BooleanField(required=False)
    message_auto_response = serializers.BooleanField(required=False)
    alert_mode = serializers.ChoiceField(required=False, choices=[k for k, _ in departments.ALERTS])
    signature = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    members = MemberInput(required=False, many=True)


class DepartmentBulk(BulkInput):
    action = serializers.ChoiceField(choices=("enable", "disable", "archive", "make_public", "make_private", "delete"))


class DepartmentList(Departments):
    """Everyone gets the transfer choices; `?view=admin` is the administrator's list, and POST adds one."""

    def get(self, request):
        if request.query_params.get("view") != "admin":
            return super().get(request)
        self._admin(request)
        return Response({"results": departments.listed(request.query_params.get("ordering") or "name")})

    def post(self, request):
        self._admin(request)
        dept = departments.save(None, validated(DepartmentInput, request))
        return Response(departments.form(dept.pk), status=status.HTTP_201_CREATED)

    def _admin(self, request):
        if not request.user.staff.isadmin:
            raise Problem(403, "forbidden", "Access Denied")


class DepartmentForm(AdminView):
    def get(self, request):
        return Response(departments.form(None))


class DepartmentDetail(AdminView):
    def get(self, request, dept_id: int):
        return Response(departments.form(dept_id))

    def patch(self, request, dept_id: int):
        departments.save(departments.find(dept_id), validated(DepartmentInput, request))
        return Response(departments.form(dept_id))


class DepartmentsBulk(AdminView):
    def post(self, request):
        data = validated(DepartmentBulk, request)
        return Response(each(data["ids"], lambda pk: departments.act(pk, data["action"])))


class DepartmentExport(AdminView):
    """?id=: the agents of one department and their role there, as CSV."""

    def get(self, request):
        value = request.query_params.get("id", "")
        if not value.isdigit():
            raise Problem(422, "invalid", "id must be a department id")
        dept = departments.find(int(value))
        roles = dict(Role.objects.values_list("pk", "name"))
        extended = dict(StaffDeptAccess.objects.filter(dept_id=dept.pk).values_list("staff_id", "role_id"))
        agents_in = Staff.objects.filter(pk__in=[*extended, *Staff.objects.filter(dept_id=dept.pk).values_list("pk", flat=True)])
        rows = [[tr(N_("Name")), tr(N_("Username")), tr(N_("Access Type")), tr(N_("Access Role"))]]
        for a in agents_in.order_by("firstname", "lastname", "pk"):
            primary = a.dept_id == dept.pk
            role = a.role_id if primary else extended[a.pk]
            rows.append([full_name(a), a.username, tr("Primary") if primary else tr("Extended"), roles.get(role, "")])
        return _csv(request, f"Department-{dept.pk}.csv", rows)


class AccessInput(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    role = serializers.IntegerField(required=False, min_value=1)
    alerts = serializers.BooleanField(required=False, default=False)


class AgentInput(serializers.Serializer):
    firstname = serializers.CharField(required=False, allow_blank=True, max_length=255)
    lastname = serializers.CharField(required=False, allow_blank=True, max_length=255)
    email = serializers.CharField(required=False, allow_blank=True, max_length=255)
    username = serializers.CharField(required=False, allow_blank=True, max_length=255)
    phone = serializers.CharField(required=False, allow_blank=True, max_length=24)
    phone_ext = serializers.CharField(required=False, allow_blank=True, max_length=6)
    mobile = serializers.CharField(required=False, allow_blank=True, max_length=24)
    backend = serializers.RegexField(r"^[\w.-]*$", required=False, allow_blank=True, max_length=32)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    department = serializers.IntegerField(required=False, min_value=1)
    role = serializers.IntegerField(required=False, min_value=1)
    admin = serializers.BooleanField(required=False)
    locked = serializers.BooleanField(required=False)
    assigned_only = serializers.BooleanField(required=False)
    vacation = serializers.BooleanField(required=False)
    assign_use_primary_role = serializers.BooleanField(required=False)
    permissions = serializers.ListField(required=False, child=serializers.CharField(max_length=64), max_length=200)
    access = AccessInput(required=False, many=True)
    teams = MemberInput(required=False, many=True)


class NewAgentInput(AgentInput):
    password = serializers.CharField(required=False, allow_blank=True, max_length=128, trim_whitespace=False)
    change_password = serializers.BooleanField(required=False, default=False)


class PasswordInput(serializers.Serializer):
    welcome_email = serializers.BooleanField(required=False, default=False)
    password = serializers.CharField(required=False, allow_blank=True, max_length=128, trim_whitespace=False)
    change_password = serializers.BooleanField(required=False, default=False)


class AgentBulk(BulkInput):
    action = serializers.ChoiceField(choices=("enable", "disable", "delete", "permissions", "department"))
    permissions = serializers.ListField(required=False, child=serializers.CharField(max_length=64), max_length=200)
    department = serializers.IntegerField(required=False, min_value=1)
    role = serializers.IntegerField(required=False, min_value=1)
    keep_access = serializers.BooleanField(required=False, default=False)


def _number(request, name: str) -> int | None:
    value = request.query_params.get(name, "")
    return int(value) if value.isdigit() else None


class Agents(AdminView):
    def get(self, request):
        staff = request.user.staff
        rows = agents.listed(request.query_params.get("ordering") or "name", _number(request, "department"),
                             _number(request, "team"))
        for row in rows:
            row["self"] = row["id"] == staff.pk
            row["created"] = stamp(row["created"], staff)
            row["last_login"] = stamp(row["last_login"], staff)
        return Response({"results": rows})

    def post(self, request):
        data = validated(NewAgentInput, request)
        password = data.pop("password", "")
        must_change = data.pop("change_password", False)
        local = not data.get("backend") or data["backend"] == "local"
        with transaction.atomic():
            agent = agents.save(None, data)
            if password and local:  # the directory keeps the password of the others
                agents.set_password(agent, password, must_change)
        out = agents.form(request.user.staff, agent.pk)
        if not password and local:
            out["welcome_email_sent"] = agents.send_access_mail(agent, "registration-staff")
        return Response(out, status=status.HTTP_201_CREATED)


class AgentForm(AdminView):
    def get(self, request):
        return Response(agents.form(request.user.staff, None))


class AgentDetail(AdminView):
    def get(self, request, staff_id: int):
        return Response(agents.form(request.user.staff, staff_id))

    def patch(self, request, staff_id: int):
        agent = agents.save(agents.find(staff_id), validated(AgentInput, request))
        if agent.pk == request.user.staff.pk:  # locking yourself is refused, so only the fingerprint can change
            request.session["fp"] = fingerprint(agent)
        return Response(agents.form(request.user.staff, staff_id))


class AgentPassword(AdminView):
    def put(self, request, staff_id: int):
        data = validated(PasswordInput, request)
        agent = agents.find(staff_id)
        if data["welcome_email"]:
            if not agents.send_access_mail(agent, "pwreset-staff"):
                raise Problem(503, "unavailable", "Unable to send the email. Please try again!")
            return Response(status=status.HTTP_204_NO_CONTENT)
        agents.set_password(agent, data.get("password") or "", data["change_password"])
        if agent.pk == request.user.staff.pk:
            agent.refresh_from_db()
            request.session["fp"] = fingerprint(agent)
        return Response(status=status.HTTP_204_NO_CONTENT)


class AgentsBulk(AdminView):
    def post(self, request):
        data = validated(AgentBulk, request)
        action, me = data["action"], request.user.staff.pk
        if action in ("enable", "disable"):
            return Response(each(data["ids"], lambda pk: agents.set_active(pk, action == "enable", me)))
        if action == "delete":
            return Response(each(data["ids"], lambda pk: agents.delete(pk, me)))
        if action == "permissions":
            if "permissions" not in data:
                raise invalid("permissions", "This field is required.")
            return Response(each(data["ids"], lambda pk: agents.set_permissions(pk, data["permissions"])))
        if "department" not in data or "role" not in data:
            raise invalid("department", "Select a valid department and role")
        return Response(each(data["ids"], lambda pk: agents.move(pk, data["department"], data["role"], data["keep_access"])))


class AgentExport(AdminView):
    def get(self, request):
        names = departments.full_names()
        roles = dict(Role.objects.values_list("pk", "name"))
        access: dict = {}
        for staff_id, dept_id, role_id in StaffDeptAccess.objects.values_list("staff_id", "dept_id", "role_id"):
            access.setdefault(staff_id, {})[dept_id] = role_id
        columns = sorted(names, key=lambda i: names[i].lower())
        rows = [[tr("Name"), tr("Username"), tr("Status"), tr("Permissions"), tr(N_("Primary Department")), *(names[i] for i in columns)]]
        for a in Staff.objects.order_by("firstname", "lastname", "pk"):
            held = {**access.get(a.pk, {}), a.dept_id: a.role_id}
            rows.append([full_name(a), a.username, tr(agents.status_of(a).title()), ",".join(agents.held(a)),
                         names.get(a.dept_id, ""), *(roles.get(held.get(i), "") for i in columns)])
        return _csv(request, "Agents.csv", rows)
