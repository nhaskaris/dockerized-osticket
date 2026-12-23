import json
import logging
import re
import time
from datetime import UTC, datetime
from types import SimpleNamespace

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError
from django.db.models import Q
from django.http import HttpResponse
from django.middleware.csrf import get_token
from rest_framework import serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import (
    Attachment,
    Config,
    Content,
    Department,
    File,
    Staff,
    Thread,
    ThreadEntry,
    Ticket,
    TicketPriority,
)

from . import (
    banlist,
    content_i18n,
    files,
    ldap_auth,
    locks,
    plugins,
    richtext,
    screen_thread,
    security,
    throttle,
    twofa,
)
from .auth import StaffSessionAuthentication, enforce_csrf, fingerprint, sign_in, sign_out
from .clientip import client_ip
from .entries import shown as shown_entries
from .i18n import N_, resolve
from .i18n.current import say, tr
from .mail.notices import company
from .mail.render import render
from .passwords import hash_new, verify
from .permissions import ticket_permissions
from .problems import Problem
from .profile import avatar_url
from .visibility import department_ids, visible_tickets

log = logging.getLogger("api.auth")


def person(staff) -> dict | None:
    if staff is None:
        return None
    return {"id": staff.pk, "name": " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username}


def me_payload(staff: Staff) -> dict:
    depts = department_ids(staff)
    return {
        "id": staff.pk,
        "username": staff.username,
        "firstname": staff.firstname or "",
        "lastname": staff.lastname or "",
        "email": staff.email or "",
        "is_admin": bool(staff.isadmin),
        "assigned_only": bool(staff.assigned_only),
        "language": staff.lang or "",
        "timezone": staff.timezone or "",
        "display_timezone": staff.timezone or Config.objects.filter(namespace="core", key="default_timezone")
        .values_list("value", flat=True).first() or "UTC",
        "departments": [{"id": d.pk, "name": content_i18n.dept_name(d)} for d in Department.objects.filter(pk__in=depts).order_by("name")],
        "two_factor": {"enabled": twofa.configured(staff), "setup_required": twofa.needs_setup(staff)},
    }


def sign_in_screen() -> dict:
    """What the agent sign-in screen shows: the "banner-staff" page and the company."""
    values = dict(Config.objects.filter(namespace="core", key__in=("allow_pw_reset", "staff_logo_id")).values_list("key", "value"))
    page = Content.objects.filter(type="banner-staff", isactive=1).first()
    scope = {"company": company()}
    logo = values.get("staff_logo_id", "")
    return {
        "title": render(page.name, scope, is_html=False) if page else "",
        "banner": richtext.clean(render(page.body, scope, is_html=True)) if page else "",
        "company": scope["company"].get("name", ""),
        "allow_reset": values.get("allow_pw_reset", "1") not in ("", "0"),
        "logo": "/api/v1/auth/logo" if logo.isdigit() and int(logo) else "",
    }


class StaffLogo(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request):
        value = Config.objects.filter(namespace="core", key="staff_logo_id").values_list("value", flat=True).first() or ""
        file = File.objects.filter(pk=int(value), ft="L", type__in=files.INLINE_IMAGES).first() if value.isdigit() else None
        if file is None:
            raise Problem(404, "not-found", "No logo is set")
        response = HttpResponse(files.content(file), content_type=file.type)
        response["X-Content-Type-Options"] = "nosniff"
        return response


class AuthConfig(APIView):
    authentication_classes = [StaffSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrf_token": get_token(request._request), "signed_in": request.user.is_authenticated, **sign_in_screen()})


class SignInInput(serializers.Serializer):
    username = serializers.CharField(max_length=255)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


def find_staff(username: str) -> Staff | None:
    username = ldap_auth.local_name(username.strip())
    if "@" in username:  # osTicket also lets an agent sign in with the email address
        found = list(Staff.objects.filter(email__iexact=username)[:2])
        return found[0] if len(found) == 1 else None
    return Staff.objects.filter(username=username).first()


def unsupported_reason(staff: Staff) -> str | None:
    if staff.backend not in (None, "", "local") and not ldap_auth.is_ldap(staff):
        return N_("This account signs in through an external service (single sign-on).")
    return twofa.problem(staff)


def password_expired(staff: Staff) -> bool:
    """passwd_reset_period, in months (0 = passwords do not expire)."""
    months = security.setting("passwd_reset_period", "0")
    if not (months.isdigit() and int(months) and staff.passwdreset):
        return False
    changed = staff.passwdreset if staff.passwdreset.tzinfo else staff.passwdreset.replace(tzinfo=UTC)
    return (datetime.now(UTC) - changed).total_seconds() > int(months) * 2629800


def upgrade_hash(staff: Staff, new_hash: str) -> None:
    """Store the stronger hash of a password just proved right. Only if the stored hash is still the one that was
    checked, so a password changed a moment ago is never overwritten. Failing to
    store it must not stop the sign-in: the old hash simply stays and is tried again next time."""
    try:
        if Staff.objects.filter(pk=staff.pk, passwd=staff.passwd).update(passwd=new_hash):
            staff.passwd = new_hash
    except DatabaseError:
        log.warning("could not store the upgraded password hash of agent %s", staff.pk, exc_info=True)


class SessionCreate(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        enforce_csrf(request)
        data = SignInInput(data=request.data)
        data.is_valid(raise_exception=True)
        username, password = data.validated_data["username"], data.validated_data["password"]
        ip = client_ip(request)
        plugins.sign_in_check(request, "agent", username)
        try:
            maximum, window = throttle.settings_from_admin()
            if throttle.over_limit(throttle.counts(username, ip, window), maximum):
                raise Problem(429, "too-many-attempts", "Maximum failed login attempts reached. Try again later.")
            staff = find_staff(username)
            if staff and ldap_auth.is_ldap(staff) and staff.isactive:  # the directory decides, not the local hash
                verdict = SimpleNamespace(ok=ldap_auth.verify(username, password), new_hash=None)
            else:
                verdict = verify(password, staff.passwd if staff else None)
            if not (verdict.ok and staff and staff.isactive):
                throttle.report(throttle.counts(username, ip, window, strike=True), maximum, username, ip)
                raise Problem(401, "invalid-credentials", "Invalid login")
            if not twofa.configured(staff):  # with a second factor the count is cleared once that is passed
                throttle.clear_account(username, ip, window)
        except throttle.ThrottleUnavailable:
            raise Problem(503, "unavailable", "Sign-in is not available right now") from None
        if reason := unsupported_reason(staff):
            raise Problem(403, "sign-in-not-supported", tr(reason) + " " + tr("Sign in on the classic panel for now."))
        if verdict.new_hash:
            upgrade_hash(staff, verdict.new_hash)
        if staff.backend in (None, "", "local") and (password_expired(staff) or plugins.must_change_password(
                "agent", staff.username, password, staff.passwdreset or staff.created)):
            Staff.objects.filter(pk=staff.pk).update(change_passwd=True)
            staff.change_passwd = True
        if twofa.configured(staff):
            started = twofa.begin(request._request, staff, twofa.backend_id(staff))
            return Response({**started, "csrf_token": get_token(request._request)}, status=status.HTTP_202_ACCEPTED)
        sign_in(request._request, staff)
        if twofa.needs_setup(staff):  # required, and not set up yet: this session may only be used to set it up
            request._request.session["enrol"] = True
        response = Response(me_payload(staff), status=status.HTTP_201_CREATED)
        response["Location"] = "/api/v1/auth/sessions/current"
        return response


class Handoff(APIView):
    """Who is signed in here, for the classic panel to sign the same agent in (PHP asks with the browser's own session
    cookie, from the web container). Refused while the session is limited to a password change or a two-factor setup:
    that agent must finish those first, and until then gets no other session anywhere."""

    permission_classes = [AllowAny]
    authentication_classes = [StaffSessionAuthentication]
    MAX_AGE = 15 * 60

    def get(self, request):
        if not request.user.is_authenticated:
            raise Problem(401, "not-signed-in", "Not signed in")
        session = request._request.session
        if session.get("enrol") or session.get("force_pw"):
            raise Problem(403, "setup-required", "Finish the required password change or two-factor setup first.")
        if time.time() - int(session.get("login_at", 0)) > self.MAX_AGE:
            raise Problem(403, "sign-in-too-old", "Sign in again.")
        staff = request.user.staff
        checked = any("agent" in c.get("scopes", []) for c in plugins.challenges())
        return Response({"staff_id": staff.pk, "username": staff.username, "bot_checked": checked})


class SessionCurrent(APIView):
    authentication_classes = [StaffSessionAuthentication]
    permission_classes = [AllowAny]

    def delete(self, request):
        sign_out(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class LanguageInput(serializers.Serializer):
    language = serializers.CharField(max_length=16)


class Me(APIView):
    enrolment_ok = True
    password_ok = True

    def get(self, request):
        return Response({**me_payload(request.user.staff), "password_change_required": bool(request._request.session.get("force_pw"))})

    def patch(self, request):
        """The language switcher of the user menu: one of the languages the help desk offers (as the PHP `langset`)."""

        data = LanguageInput(data=request.data)
        data.is_valid(raise_exception=True)
        code = data.validated_data["language"]
        if code not in resolve.enabled():
            raise serializers.ValidationError({"language": ["Unknown language."]})
        staff = request.user.staff
        Staff.objects.filter(pk=staff.pk).update(lang=code, updated=datetime.now(UTC))
        return Response(me_payload(Staff.objects.get(pk=staff.pk)))


class PasswordInput(serializers.Serializer):
    current_password = serializers.CharField(max_length=128, trim_whitespace=False)
    new_password = serializers.CharField(max_length=128, trim_whitespace=False)


class MePassword(APIView):
    password_ok = True  # also the one thing an agent who must change the password may do

    def put(self, request):
        data = PasswordInput(data=request.data)
        data.is_valid(raise_exception=True)
        current, new = data.validated_data["current_password"], data.validated_data["new_password"]
        staff = request.user.staff
        ip = client_ip(request)
        try:
            maximum, window = throttle.settings_from_admin()
            if throttle.over_limit(throttle.counts(staff.username, ip, window), maximum):
                raise Problem(429, "too-many-attempts", "Too many wrong passwords. Try again later.")
            if not verify(current, staff.passwd).ok:
                throttle.counts(staff.username, ip, window, strike=True)
                raise serializers.ValidationError({"current_password": ["The current password is not right."]})
        except throttle.ThrottleUnavailable:
            raise Problem(503, "unavailable", "Changing the password is not available right now") from None
        if new == current:
            raise serializers.ValidationError({"new_password": ["Choose a password you do not use already."]})
        who = SimpleNamespace(username=staff.username, first_name=staff.firstname, last_name=staff.lastname,
                              email=staff.email)
        try:
            validate_password(new, user=who)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)}) from None
        new_hash = hash_new(new)
        now = datetime.now(UTC)
        try:
            changed = Staff.objects.filter(pk=staff.pk, passwd=staff.passwd).update(
                passwd=new_hash, change_passwd=False, passwdreset=now, updated=now)
        except DatabaseError:
            log.exception("could not store the new password of agent %s", staff.pk)
            raise Problem(503, "unavailable", "Changing the password is not available right now") from None
        if not changed:
            raise Problem(409, "conflict", "The password was changed in the meantime. Sign in again.")
        staff.passwd = new_hash
        request._request.session["fp"] = fingerprint(staff)  # this session stays valid, every other one ends
        request._request.session.pop("force_pw", None)
        return Response(status=status.HTTP_204_NO_CONTENT)


class Pagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


ORDERING = {"created": "created", "updated": "updated", "number": "number", "due": "duedate", "closed": "closed"}
STATUS = {"open": ("open",), "closed": ("closed",), "any": ("open", "closed")}


def priorities() -> dict[int, TicketPriority]:
    return {p.pk: p for p in TicketPriority.objects.all()}


def ticket_payload(t: Ticket, prio: dict) -> dict:
    cdata = getattr(t, "cdata", None)
    try:
        priority = prio.get(int(cdata.priority)) if cdata and cdata.priority else None
    except ValueError:
        priority = None
    user = t.user
    return {
        "id": t.pk,
        "number": t.number or "",
        "subject": (cdata.subject if cdata else "") or "",
        "status": {"id": t.status_id, "name": content_i18n.status_name(t.status), "state": t.status.state} if t.status else None,
        "priority": {"id": priority.pk, "name": content_i18n.priority_name(priority), "color": priority.priority_color}
        if priority else None,
        "department": {"id": t.dept_id, "name": content_i18n.dept_name(t.dept)} if t.dept else None,
        "assignee": person(t.staff),
        "team": {"id": t.team_id, "name": content_i18n.team_name(t.team)} if t.team else None,
        "user": {"id": user.pk, "name": user.name,
                 "email": user.default_email.address if user.default_email else None} if user else None,
        "source": (t.source or "").lower(),
        "is_overdue": bool(t.isoverdue),
        "is_answered": bool(t.isanswered),
        "due_date": t.duedate,
        "created": t.created,
        "updated": t.updated,
        "closed": t.closed,
    }


def can_payload(staff, ticket) -> dict:
    allowed = ticket_permissions(staff, ticket)
    return {name: key in allowed for name, key in (
        ("reply", "ticket.reply"), ("close", "ticket.close"), ("assign", "ticket.assign"),
        ("edit", "ticket.edit"), ("transfer", "ticket.transfer"), ("delete", "ticket.delete"))} | _can_start(staff)


def _can_start(staff) -> dict:
    """"Create Ticket" / "Create Task" on a message need the permission in any of the agent's roles."""
    from . import create, tasks  # late: both import this module

    return {"new_ticket": create.can_create(staff), "new_task": tasks.has_anywhere(staff, tasks.CREATE)}


def all_tickets():
    return (
        Ticket.objects.all()
        .select_related("status", "dept", "staff", "team", "topic", "lock", "user", "user__default_email", "cdata")
    )


def visible_queryset(staff):
    return all_tickets().filter(visible_tickets(staff))


def list_queryset(staff, params):
    """The tickets a list request (status, assignee, q, queue, adv, ordering) asks for, in order; the list and its
    export share it. A queue or an advanced search (adv: the search dialog's answers as JSON) decides by itself
    which tickets are open or closed; status is applied on top only when it is given."""
    from . import queues  # late: queues imports the visibility rules next to this module
    from .directory import has_perm

    scope, default_order, keywords = None, [], ""
    text = params.get("q", "").strip()[:200]
    searching = bool(text)
    if params.get("queue") not in (None, ""):
        if not str(params["queue"]).isdigit():
            raise serializers.ValidationError({"queue": ["Use a queue id."]})
        queue = queues.find(staff, int(params["queue"]))
        scope, default_order = queues.queue_filter(staff, queue), queues.default_ordering(staff, queue)
        keywords = queues.keywords_of(staff, queue)
        searching = searching or (queue.staff_id == staff.pk and not queue.flags & queues.FLAG_QUEUE)
    elif params.get("adv") not in (None, ""):
        try:
            answers = json.loads(params["adv"])
        except ValueError:
            raise serializers.ValidationError({"adv": ["Send the search as JSON."]}) from None
        criteria = queues.adv_to_criteria(staff, answers)
        if not criteria:
            raise serializers.ValidationError({"adv": ["No criteria specified."]})
        searching = True
        scope = queues.search_q(staff, criteria)
        keywords = next((c[2] for c in criteria if c[0] == ":keywords"), "")
    owner = {}
    for name, lookup in (("user", "user_id"), ("org", "user__org_id")):
        if (value := params.get(name)) not in (None, ""):
            if not str(value).isdigit() or not int(value):
                raise serializers.ValidationError({name: ["Use an id."]})
            owner[lookup] = int(value)
    state = params.get("status", None if scope is not None or owner else "open")
    if state is not None and state not in STATUS:
        raise serializers.ValidationError({"status": ["Use open, closed or any."]})
    # ignoreVisibilityConstraints(): a search (not a queue) lists every ticket for agents with search.all
    qs = all_tickets() if searching and has_perm(staff, "search.all") else visible_queryset(staff)
    qs = qs.filter(**owner)
    if scope is not None:
        qs = qs.filter(scope)
    if state is not None:
        qs = qs.filter(status__state__in=STATUS[state])
    if (assignee := params.get("assignee")) is not None:
        if assignee == "me":
            qs = qs.filter(staff_id=staff.pk)
        elif assignee.isdigit():
            qs = qs.filter(staff_id=int(assignee))
        else:
            raise serializers.ValidationError({"assignee": ["Use me or an agent id."]})
    if text:
        qs = qs.filter(Q(number__startswith=text) | Q(cdata__subject__icontains=text))
    if "ordering" not in params and keywords:
        return qs.order_by(queues.keyword_rank(keywords).desc(), "-created", "-ticket_id")
    if "ordering" not in params and default_order:
        return qs.order_by(*default_order, "-ticket_id")
    ordering = params.get("ordering", "-created")
    field = ORDERING.get(ordering.lstrip("-"))
    if field is None:
        raise serializers.ValidationError({"ordering": [say('Use one of: %s, with - for descending.', ', '.join(sorted(ORDERING)))]})
    return qs.order_by(("-" if ordering.startswith("-") else "") + field, "-ticket_id")


class TicketList(APIView):
    def get(self, request):
        qs = list_queryset(request.user.staff, request.query_params)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        prio = priorities()
        return paginator.get_paginated_response([ticket_payload(t, prio) for t in page])


ENTRY_TYPES = {ThreadEntry.MESSAGE: "message", ThreadEntry.RESPONSE: "response", ThreadEntry.NOTE: "note"}


def attachments_of(entry_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for a in Attachment.objects.filter(type="H", object_id__in=entry_ids).select_related("file"):
        out.setdefault(a.object_id, []).append({"id": a.pk, "name": a.name or a.file.name, "size": a.file.size,
                                                "type": a.file.type, "inline": bool(a.inline), "_key": a.file.key})
    return out


def actions_close_blocker(ticket: Ticket) -> str | None:
    from . import actions  # late: actions imports views' helpers' siblings
    return None if ticket.status and ticket.status.state != "open" else actions._close_blockers(ticket)


CID_SOURCE = re.compile(r"""(<img\b[^>]*?\ssrc\s*=\s*)(["'])cid:([\w.-]{32})\2""", re.I | re.S)


def show_inline_images(body: str, attachments: list[dict], ticket_id: int) -> str:
    """The text of an entry shows its pictures as cid:<file key>; point them at the attachment download of the ticket."""
    urls = {a["_key"]: f"/api/v1/tickets/{ticket_id}/attachments/{a['id']}" for a in attachments if a["inline"]}
    return CID_SOURCE.sub(lambda m: f"{m.group(1)}{m.group(2)}{urls[m.group(3)]}{m.group(2)}" if m.group(3) in urls else m.group(0), body)


def entry_payload(e: ThreadEntry, attachments: list[dict] | None = None, ticket_id: int | None = None) -> dict:
    if attachments is None:
        attachments = attachments_of([e.pk]).get(e.pk, [])
    body = show_inline_images(e.body, attachments, ticket_id) if ticket_id and e.format == "html" and "cid:" in (e.body or "") else e.body
    return {
        "attachments": [{k: v for k, v in a.items() if not k.startswith("_")} for a in attachments],
        "id": e.pk,
        "type": ENTRY_TYPES.get(e.type, e.type),
        "poster": e.poster,
        "staff": person(e.staff),
        "user": {"id": e.user.pk, "name": e.user.name} if e.user else None,
        "title": e.title or "",
        "body": body,
        "format": e.format,
        "created": e.created,
        "updated": e.updated,
    }


def _picture(entry: ThreadEntry) -> str:
    if entry.staff:
        return avatar_url(entry.staff)
    user = entry.user
    return screen_thread.gravatar(user.default_email.address if user and user.default_email else "")


def screen_extras(e: ThreadEntry, payload: dict) -> dict:
    """What the agent's screens add to an entry: safe HTML, the poster's picture, whether it was edited."""
    body = payload["body"] or ""
    if e.format != "html":
        body = f'<div style="white-space:pre-wrap">{body}</div>'  # text bodies are stored escaped
    return payload | {"html": richtext.clean(body), "avatar": _picture(e), "edited": bool(e.flags & 0x2)}


def screen_entry(e: ThreadEntry, attachments: list[dict], ticket_id: int) -> dict:
    return screen_extras(e, entry_payload(e, attachments, ticket_id))


class TicketDetail(APIView):
    def get(self, request, ticket_id: int):
        ticket = visible_queryset(request.user.staff).filter(pk=ticket_id).first()
        if ticket is None:
            raise Problem(404, "not-found", "No such ticket")
        out = ticket_payload(ticket, priorities())
        out["can"] = can_payload(request.user.staff, ticket)
        out["lock"] = locks.info(ticket, request.user.staff)
        address = ticket.user.default_email.address if ticket.user and ticket.user.default_email else ""
        out["banned"] = banlist.includes(address)
        out["help_topic"] = content_i18n.topic_name(ticket.topic) if ticket.topic else None
        out["due"] = ticket.duedate or ticket.est_duedate
        out["close_blocker"] = actions_close_blocker(ticket)
        thread = Thread.objects.filter(object_id=ticket.pk, object_type__in=("T", "C")).first()
        entries = (shown_entries().filter(thread=thread).select_related("staff", "user", "user__default_email")
                   .order_by("created", "pk") if thread else [])
        att = attachments_of([e.pk for e in entries])
        staff = request.user.staff
        allowed, manager = ticket_permissions(staff, ticket), bool(ticket.dept_id) and ticket.dept.manager_id == staff.pk
        out["can"]["refer"] = manager or "ticket.refer" in allowed
        out["can"]["answer"] = manager or "ticket.markanswered" in allowed
        everyone = manager or "thread.edit" in allowed
        out["thread"] = {
            "id": thread.pk if thread else None,
            "entries": [screen_entry(e, att.get(e.pk, []), ticket.pk)
                        | {"editable": bool(e.staff_id or e.user_id) and (everyone or e.staff_id == staff.pk)}
                        for e in entries],
        } | ({"events": screen_thread.event_lines(thread)} if thread else {})
        return Response(out)

