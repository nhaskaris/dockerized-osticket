import hashlib
import hmac
import time
from dataclasses import dataclass

from django.conf import settings
from django.middleware.csrf import rotate_token
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import IsAuthenticated

from osticket.models import Config, Staff

from .clientip import client_ip
from .i18n.current import activate
from .security import staff_session_alive

KEYS = ("staff_id", "fp", "login_at")


def fingerprint(staff: Staff) -> str:
    """What a session is bound to: the password, the active flag and the chosen second factor, so changing any of them
    (also from another session or by an administrator) ends the sessions that were opened before."""
    second = (Config.objects.filter(namespace=f"staff.{staff.pk}", key="default_2fa").values_list("value", flat=True).first() or "")
    material = f"{staff.pk}:{staff.passwd or ''}:{int(bool(staff.isactive))}:{second}"
    return hmac.new(settings.SECRET_KEY.encode(), material.encode(), hashlib.sha256).hexdigest()[:32]


@dataclass
class Principal:
    staff: Staff
    is_authenticated: bool = True
    is_anonymous: bool = False

    @property
    def pk(self) -> int:
        return self.staff.pk

    def __str__(self) -> str:
        return self.staff.username


def sign_in(request, staff: Staff) -> None:
    request.session.flush()  # a fresh session: nothing from before the sign-in survives
    request.session["staff_id"] = staff.pk
    request.session["fp"] = fingerprint(staff)
    request.session["login_at"] = int(time.time())
    request.session["seen"] = request.session["login_at"]
    request.session["ip"] = client_ip(request)
    if staff.change_passwd:  # the password must be changed first: only PUT /me/password (and GET /me) work until then
        request.session["force_pw"] = True
    rotate_token(request)


def sign_out(request) -> None:
    request.session.flush()
    rotate_token(request)


def enforce_csrf(request) -> None:
    SessionAuthentication().enforce_csrf(request)


class SignedIn(IsAuthenticated):
    """Signed in and, when it applies, with the password changed (session flag `force_pw`: only views marked
    `password_ok = True`) and two-factor authentication set up (flag `enrol`: only views marked `enrolment_ok = True`)."""

    def has_permission(self, request, view):
        from .problems import Problem  # late: DRF imports this module while it is itself being imported

        allowed = super().has_permission(request, view)
        if allowed and request._request.session.get("force_pw") and not getattr(view, "password_ok", False):
            raise Problem(403, "password-change-required", "You must change your password first.")
        if allowed and request._request.session.get("enrol") and not getattr(view, "enrolment_ok", False):
            raise Problem(403, "two-factor-setup-required", "Set up two-factor authentication first (My Profile).")
        return allowed


class StaffSessionAuthentication(SessionAuthentication):
    def authenticate(self, request):
        session = request._request.session
        staff_id = session.get("staff_id")
        if not staff_id:
            return None
        staff = Staff.objects.filter(pk=staff_id).first()
        valid = (
            staff is not None
            and staff.isactive
            and hmac.compare_digest(session.get("fp", ""), fingerprint(staff))
            and staff_session_alive(request._request)
        )
        if not valid:
            session.flush()
            return None
        activate(request._request, staff.lang or "")
        self.enforce_csrf(request)
        return Principal(staff), None

    def authenticate_header(self, request):
        return "Session"  # makes DRF answer 401, not 403, when nobody is signed in
