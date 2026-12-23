"""The small look-ups the screens use: departments, users while typing, the agent directory."""

from django.db.models import Q
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Department, Staff, StaffDeptAccess, User

from . import actions, content_i18n, create
from .i18n.current import say
from .phone import format_phone
from .problems import Problem
from .visibility import department_ids


def active_departments() -> list[Department]:
    return [d for d in Department.objects.order_by("name") if not d.flags & actions.DEPT_ARCHIVED]


class Departments(APIView):
    """The departments a ticket can be transferred to (Dept::getDepartments(activeonly))."""

    def get(self, request):
        return Response({"results": [{"id": d.pk, "name": content_i18n.dept_name(d)} for d in active_departments()]})


def searchable(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum() or ch in "@.-_+ ").strip()


class UserLookup(APIView):
    """Known users by name or e-mail address while the agent types the requester of a ticket."""

    def get(self, request):
        staff = request.user.staff
        if not (create.can_create(staff) or create._staff_perm(staff, "user.dir")):
            raise actions.denied()
        text = searchable(request.query_params.get("q", ""))
        found = []
        if len(text) >= 2:
            users = (User.objects.filter(Q(name__icontains=text) | Q(emails__address__icontains=text))
                     .select_related("default_email").distinct().order_by("name", "pk")[:8])
            found = [{"id": u.pk, "name": u.name, "email": u.default_email.address if u.default_email else ""} for u in users]
        return Response({"results": found})


class DirectoryPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


SORTS = {"name": ("firstname", "lastname"), "email": ("email",), "dept": ("dept__name",), "phone": ("phone",),
         "mobile": ("mobile",), "ext": ("phone_ext",)}


class AgentDirectory(APIView):
    """The agents of the departments this agent can see (everyone, with the 'see all agents' permission)."""

    def get(self, request):
        staff = request.user.staff
        params = request.query_params
        agents = Staff.objects.select_related("dept")
        if not create._staff_perm(staff, "visibility.agents") and (depts := department_ids(staff)):
            shared = StaffDeptAccess.objects.filter(dept_id__in=depts).values("staff_id")
            agents = agents.filter(Q(dept_id__in=depts) | Q(pk__in=shared))
        if text := params.get("q", "").strip():
            if text.isdigit():
                agents = agents.filter(Q(phone__contains=text) | Q(phone_ext__contains=text) | Q(mobile__contains=text))
            elif "@" in text and "." in text:
                agents = agents.filter(email=text)
            else:
                agents = agents.filter(Q(email__contains=text) | Q(lastname__contains=text) | Q(firstname__contains=text))
        if dept := params.get("dept"):
            if not dept.isdigit():
                raise Problem(422, "invalid", "dept must be a department id")
            agents = agents.filter(dept_id=int(dept))
        key = params.get("sort", "name")
        if key not in SORTS:
            raise Problem(422, "invalid", say('sort must be one of %s', ', '.join(SORTS)))
        columns = SORTS[key]
        if key == "name" and actions.core_config("agent_name_format", "full") in ("last", "lastfirst", "legal"):
            columns = ("lastname", "firstname")
        prefix = "-" if params.get("dir", "asc").lower() == "desc" else ""
        paginator = DirectoryPagination()
        page = paginator.paginate_queryset(agents.order_by(*[prefix + c for c in columns], "staff_id"), request, view=self)
        response = paginator.get_paginated_response([
            {"id": a.pk, "name": " ".join(filter(None, [a.firstname, a.lastname])) or a.username,
             "department": content_i18n.dept_name(a.dept) if a.dept else "", "email": a.email or "", "phone": format_phone(a.phone),
             "ext": a.phone_ext or "", "mobile": format_phone(a.mobile)} for a in page])
        visible = set(department_ids(staff))
        see_all = create._staff_perm(staff, "visibility.departments") or not visible
        response.data["departments"] = [{"id": d.pk, "name": content_i18n.dept_name(d)} for d in active_departments() if see_all or d.pk in visible]
        return response
