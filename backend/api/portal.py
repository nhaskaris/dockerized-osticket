"""What every portal (end user) view shares: no agent sign-in, the offline switch, who the visitor is."""

import hashlib
import hmac
import time
from dataclasses import dataclass

from django.conf import settings
from django.middleware.csrf import rotate_token
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import SAFE_METHODS, AllowAny
from rest_framework.views import APIView

from osticket.models import Config, ThreadCollaborator, Ticket, User, UserAccount

from .auth import enforce_csrf
from .problems import Problem
from .translations import choose_language


def core(key: str, default: str = "") -> str:
    value = Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first()
    return default if value is None else value


def switched_on(key: str, default: str = "0") -> bool:
    return core(key, default) not in ("", "0")


CONFIRMED, LOCKED, REQUIRE_RESET, FORBID_RESET = 0x1, 0x2, 0x4, 0x8
SESSION = "portal"


@dataclass
class Visitor:
    user: User
    account: UserAccount | None
    ticket_id: int | None

    @property
    def guest(self) -> bool:
        return self.ticket_id is not None

    @property
    def must_change_password(self) -> bool:
        return bool(not self.guest and self.account and self.account.status & REQUIRE_RESET)


def fingerprint(user: User, account: UserAccount | None) -> str:
    """What a session is bound to: a new password, address or lock ends the sessions opened before."""
    address = user.default_email.address if user.default_email else ""
    bound = f"{account.passwd or ''}:{account.status & (CONFIRMED | LOCKED)}" if account else ""
    material = f"portal:{user.pk}:{address.lower()}:{bound}"
    return hmac.new(settings.SECRET_KEY.encode(), material.encode(), hashlib.sha256).hexdigest()[:32]


def on_ticket(user: User, ticket: Ticket) -> bool:
    if ticket.user_id == user.pk:
        return True
    return ThreadCollaborator.objects.filter(thread__object_type="T", thread__object_id=ticket.pk, user=user).exists()


def sign_in(request, user: User, account: UserAccount | None, ticket_id: int | None = None) -> None:
    request.session.cycle_key()
    now = int(time.time())
    request.session[SESSION] = {"user": user.pk, "ticket": ticket_id, "at": now, "seen": now,
                                "fp": fingerprint(user, None if ticket_id else account)}
    rotate_token(request._request)


def sign_out(request) -> None:
    request.session.pop(SESSION, None)
    rotate_token(request._request)


def _resolve(data: dict) -> Visitor | None:
    now = time.time()
    lifetime = core("client_session_max_lifetime", "0")
    lifetime = int(lifetime) * 60 if lifetime.isdigit() and int(lifetime) else settings.SESSION_ABSOLUTE_SECONDS
    if now - data.get("at", 0) >= lifetime:
        return None
    idle = core("client_session_timeout", "30")
    if idle.isdigit() and int(idle) and now - data.get("seen", 0) >= int(idle) * 60:
        return None
    user = User.objects.filter(pk=data.get("user")).select_related("default_email", "org").first()
    if user is None:
        return None
    ticket_id = data.get("ticket")
    account = UserAccount.objects.filter(user=user).first()
    if ticket_id:
        ticket = Ticket.objects.filter(pk=ticket_id).first()
        if ticket is None or not on_ticket(user, ticket):
            return None
    elif account is None or account.status & LOCKED or not account.status & CONFIRMED:
        return None
    if not hmac.compare_digest(data.get("fp", ""), fingerprint(user, None if ticket_id else account)):
        return None
    return Visitor(user, account, ticket_id)


def visitor(request) -> Visitor | None:
    """The signed-in end user, checked again on every request."""
    data = request.session.get(SESSION)
    if not data:
        return None
    found = _resolve(data)
    if found is None:
        request.session.pop(SESSION, None)
        return None
    request.session[SESSION] = {**data, "seen": int(time.time())}
    return found


def language(request) -> str:
    return choose_language(request, None)


def online() -> bool:
    return switched_on("isonline", "1")


def require_visitor(request) -> Visitor:
    found = visitor(request)
    if found is None:
        raise Problem(401, "not-signed-in", "Authentication Required")
    return found


@method_decorator(never_cache, name="dispatch")
class PortalView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    offline_ok = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in SAFE_METHODS:
            enforce_csrf(request)
        if not self.offline_ok and not online():
            raise Problem(503, "offline", "The help desk is offline")
