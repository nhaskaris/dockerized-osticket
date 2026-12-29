"""The restrictions an administrator sets in Settings > System and Agents, as the PHP panel applies them."""

import time

from django.conf import settings
from django.http import JsonResponse

from osticket.models import Config

from .clientip import client_ip


def setting(key: str, default: str = "") -> str:
    value = Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first()
    return default if value is None else str(value)


def minutes(key: str, default: int) -> int:
    """A time limit in seconds; `default` when the setting is unset or 0."""
    value = setting(key)
    return int(value) * 60 if value.isdigit() and int(value) else default


def ip_allowed(request, portal: bool) -> bool:
    """The IP access list (acl), for the side acl_backend names: 1 both, 2 client portal, 3 staff panel."""
    allowed = [a for a in setting("acl").replace(" ", "").split(",") if a]
    if not allowed:
        return True
    applies = setting("acl_backend", "0")
    if portal:
        if applies in ("0", "3") or (applies == "2" and request.session.get("staff_id")):
            return True
    elif applies in ("0", "2"):
        return True
    return client_ip(request) in allowed


class AccessListMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        # auth/handoff is asked by the web container, which has applied the list to that browser itself
        if path.startswith("/api/v1/") and path != "/api/v1/auth/handoff" \
                and not ip_allowed(request, path.startswith("/api/v1/portal")):
            from .problems import CONTENT_TYPE, body  # late: DRF imports this module

            return JsonResponse(body(403, "access-denied", "Access denied"), status=403, content_type=CONTENT_TYPE)
        return self.get_response(request)


def staff_session_alive(request) -> bool:
    """Idle time, total lifetime and (when on) the address the agent signed in from."""
    session, now = request.session, time.time()
    started = int(session.get("login_at", 0))
    if now - started >= minutes("staff_session_max_lifetime", settings.SESSION_ABSOLUTE_SECONDS):
        return False
    idle = minutes("staff_session_timeout", settings.SESSION_COOKIE_AGE)
    if now - int(session.get("seen", started)) >= idle:
        return False
    if (setting("staff_ip_binding", "0") not in ("0", "") and request.path_info != "/api/v1/auth/handoff"
            and session.get("ip") != client_ip(request)):
        return False
    session["seen"] = int(now)
    session.set_expiry(idle)
    return True


class MethodOverrideMiddleware:
    """PUT, PATCH and DELETE sent as POST, for proxies that refuse them. CSRF is checked as for any of the three."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        wanted = request.META.get("HTTP_X_HTTP_METHOD_OVERRIDE")
        if request.method == "POST" and wanted in ("PUT", "PATCH", "DELETE"):
            request.method = request.META["REQUEST_METHOD"] = wanted
        return self.get_response(request)
