"""Who is signed in: a cookie session that holds only the agent's id, and the agent is read again on every request.

The session is a signed cookie (no session table, so the backend's database user needs no extra rights). It holds
the agent id, the time of sign-in and a fingerprint of the stored password hash: a changed password or a locked
account therefore ends every session at once, and a session older than SESSION_ABSOLUTE_SECONDS is refused however
active. Signing out removes the cookie; a copy of the cookie kept elsewhere lives until its age or the next
password change, which is the price of having no session table.
"""

import hashlib
import hmac
import time
from dataclasses import dataclass

from django.conf import settings
from django.middleware.csrf import rotate_token
from rest_framework.authentication import SessionAuthentication

from osticket.models import Staff

KEYS = ("staff_id", "fp", "login_at")


def fingerprint(staff: Staff) -> str:
    material = f"{staff.pk}:{staff.passwd or ''}:{int(bool(staff.isactive))}"
    return hmac.new(settings.SECRET_KEY.encode(), material.encode(), hashlib.sha256).hexdigest()[:32]


@dataclass
class Principal:
    """What a request knows about the agent (DRF's request.user)."""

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
    rotate_token(request)


def sign_out(request) -> None:
    request.session.flush()
    rotate_token(request)


def enforce_csrf(request) -> None:
    SessionAuthentication().enforce_csrf(request)


class StaffSessionAuthentication(SessionAuthentication):
    """Session cookie + CSRF token (unsafe methods need X-CSRFToken), as docs/rest-api.md says."""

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
            and time.time() - int(session.get("login_at", 0)) < settings.SESSION_ABSOLUTE_SECONDS
        )
        if not valid:
            session.flush()
            return None
        self.enforce_csrf(request)
        return Principal(staff), None

    def authenticate_header(self, request):
        return "Session"  # makes DRF answer 401, not 403, when nobody is signed in
