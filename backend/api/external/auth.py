"""The X-API-Key header (ApiController and class API): the key, its address list, expiry, rate limit and scopes, and the
departments and help topics it is limited to."""

import hashlib
import ipaddress
import time

from django.db.models import F, Q
from django.utils import timezone
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.renderers import JSONRenderer
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from osticket.models import ApiKey, Ticket

from ..clientip import client_ip
from ..i18n import N_
from ..problems import CONTENT_TYPE, Problem
from . import xmlformat

SWITCHES = {"create": "can_create_tickets", "reply": "can_reply_tickets", "cron": "can_exec_cron"}


class Throttle(AnonRateThrottle):
    """Per address, for requests with a wrong key too; a key has its own limit on top."""

    rate = "600/min"
    scope = "external-api"


def _matches(rule: str, ip: str) -> bool:
    try:
        address = ipaddress.ip_address(ip)
        if "/" in rule:
            return address in ipaddress.ip_network(rule, strict=False)
        return address == ipaddress.ip_address(rule)
    except ValueError:
        return False


def allows_address(key: ApiKey, ip: str) -> bool:
    rules = [key.ipaddr, *(key.extra_ips or "").split()]
    return not key.ipaddr or key.ipaddr == "0.0.0.0" or any(_matches(rule.strip(","), ip) for rule in rules)  # noqa: S104 - means any address  # nosec B104


def find(sent: str) -> ApiKey | None:
    """Keys are kept as their SHA-256; one an old PHP version stored as typed still works."""
    if not sent or sent.startswith("sha256:") or len(sent) > 200:
        return None
    hashed = "sha256:" + hashlib.sha256(sent.encode()).hexdigest()
    return ApiKey.objects.filter(Q(apikey=hashed) | Q(apikey=sent) | Q(old_key=hashed, old_until__gt=timezone.now())).first()


def _wait(key: ApiKey) -> int:
    """Seconds until the key may be used again, else 0; counts this request."""
    if not key.rate_limit:
        return 0
    now = int(time.time())
    window = now - now % 60
    ApiKey.objects.filter(pk=key.pk).exclude(win_start=window).update(win_start=window, win_count=0)
    counted = ApiKey.objects.filter(pk=key.pk, win_count__lt=key.rate_limit).update(win_count=F("win_count") + 1)
    return 0 if counted else window + 60 - now


def require(request, scope: str) -> ApiKey:
    key = find(request.META.get("HTTP_X_API_KEY", ""))
    if key is None:
        raise Problem(401, "invalid-key", N_("Valid API key required"))
    ip = client_ip(request)
    if not key.isactive or not allows_address(key, ip):
        raise Problem(401, "invalid-key", N_("API key not found/active or source IP not authorized"))
    if key.expires and key.expires <= timezone.now():
        raise Problem(401, "invalid-key", N_("API key has expired"))
    if wait := _wait(key):
        raise Problem(429, "throttled", N_("Too many requests for this API key"), retry_after=wait)
    ApiKey.objects.filter(pk=key.pk).update(last_used=timezone.now(), last_ip=ip[:64], uses=F("uses") + 1)
    switch = SWITCHES.get(scope)
    scopes = {s.strip() for s in (key.scopes or "").split(",")}
    if not (getattr(key, switch) if switch else scope in scopes):
        raise Problem(403, "forbidden", N_("API key not authorized for this action"))
    return key


def _ids(raw: str | None) -> set[int]:
    return {int(part) for part in (raw or "").split(",") if part.strip().isdigit() and int(part)}


def check_limits(key: ApiKey, dept_id: int | None, topic_id: int | None) -> None:
    if (topics := _ids(key.topic_ids)) and topic_id not in topics:
        raise Problem(403, "forbidden", N_("This API key is not allowed to use that help topic"))
    if (depts := _ids(key.dept_ids)) and dept_id not in depts:
        raise Problem(403, "forbidden", N_("This API key is not allowed to use that department"))


def tickets(key: ApiKey):
    """The tickets this key may see."""
    found = Ticket.objects.all()
    if depts := _ids(key.dept_ids):
        found = found.filter(dept_id__in=depts)
    if topics := _ids(key.topic_ids):
        found = found.filter(topic_id__in=topics)
    return found


def ticket(key: ApiKey, ref: str) -> Ticket:
    """By ticket number first, then by id; a ticket outside the key's limits is as if it did not exist."""
    found = tickets(key).filter(number=ref).first() or (tickets(key).filter(pk=int(ref)).first() if ref.isdigit() else None)
    if found is None:
        raise Problem(404, "not-found", N_("Ticket not found"))
    return found


class KeyView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [Throttle]
    parser_classes = [JSONParser, xmlformat.XMLParser, xmlformat.TextXMLParser]
    renderer_classes = [JSONRenderer, xmlformat.XMLRenderer]
    content_negotiation_class = xmlformat.Negotiation

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        if isinstance(getattr(response, "accepted_renderer", None), xmlformat.XMLRenderer):
            if getattr(response, "content_type", None) == CONTENT_TYPE:
                response.content_type = "application/problem+xml"
        return response
