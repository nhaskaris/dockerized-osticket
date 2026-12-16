"""Limits on failed sign-ins, kept in osTicket's config table so every worker and replica shares them.

Same idea as the PHP side (ConfigLoginThrottleStore): failures are counted in 10-second buckets per account+address
and per address, and a sign-in is refused when the counts in the window go over the limit set in the admin panel
(staff_max_logins within staff_login_timeout minutes). The keys are different from PHP's (they need its secret
salt), so the two sides count separately. If the table cannot be read or written the sign-in is refused.
"""

import hashlib
import hmac
import time
from datetime import UTC, datetime

from django.conf import settings
from django.db import DatabaseError, IntegrityError
from django.db.models import CharField, F, IntegerField, Sum
from django.db.models.functions import Cast, Least

from osticket.models import Config

BUCKET = 10
NAMESPACE = "security.login.api.staff"


class ThrottleUnavailable(Exception):
    pass


def settings_from_admin() -> tuple[int, int]:
    """(failures allowed, window in seconds), as set in Admin Panel > Settings > Access."""
    rows = dict(
        Config.objects.filter(namespace="core", key__in=["staff_max_logins", "staff_login_timeout"])
        .values_list("key", "value")
    )
    try:
        maximum = int(rows.get("staff_max_logins", 4))
        window = int(rows.get("staff_login_timeout", 2)) * 60
    except ValueError:
        maximum, window = 4, 120
    return max(maximum, 1), min(max(window, 60), 3600)


def _subject(scope: str, username: str, ip: str) -> str:
    return f"{username.strip().lower()}\0{ip}" if scope == "account" else ip


def _key(bucket: int, subject: str) -> str:
    digest = hmac.new(settings.SECRET_KEY.encode(), subject.encode(), hashlib.sha256).hexdigest()[:50]
    return datetime.fromtimestamp(bucket * BUCKET, UTC).strftime("%Y%m%d%H%M%S") + digest


def _keys(now: float, window: int, subject: str) -> list[str]:
    first, last = int((now - window) // BUCKET), int(now // BUCKET)
    return [_key(b, subject) for b in range(first, last + 1)]


def _strike(namespace: str, key: str) -> None:
    rows = Config.objects.filter(namespace=namespace, key=key)
    bump = {"value": Cast(Least(Cast(F("value"), IntegerField()) + 1, 1000000), CharField()),
            "updated": datetime.now(UTC)}
    if rows.update(**bump):
        return
    try:
        Config.objects.create(namespace=namespace, key=key, value="1", updated=datetime.now(UTC))
    except IntegrityError:  # another worker created the row a moment ago
        rows.update(**bump)


def counts(username: str, ip: str, window: int, *, strike: bool = False) -> dict[str, int]:
    now = time.time()
    out = {}
    try:
        for scope in ("account", "source"):
            namespace = f"{NAMESPACE}.{scope}"
            subject = _subject(scope, username, ip)
            if strike:
                key = _key(int(now // BUCKET), subject)
                _strike(namespace, key)
            total = Config.objects.filter(namespace=namespace, key__in=_keys(now, window, subject)) \
                .annotate(n=Cast("value", IntegerField())).aggregate(t=Sum("n"))["t"]
            out[scope] = int(total or 0)
        if strike and int(now) % 997 == 0:  # now and then remove what is far past any window
            old = _key(int((now - 2 * 3600) // BUCKET), "")[:14]
            Config.objects.filter(namespace__startswith=NAMESPACE, key__lt=old).delete()
    except DatabaseError as exc:
        raise ThrottleUnavailable from exc
    return out


def over_limit(found: dict[str, int], maximum: int) -> bool:
    return found["account"] > maximum or found["source"] > max(100, maximum * 20)


def clear_account(username: str, ip: str, window: int) -> None:
    try:
        subject = _subject("account", username, ip)
        Config.objects.filter(namespace=f"{NAMESPACE}.account", key__in=_keys(time.time(), window, subject)).delete()
    except DatabaseError:
        pass  # a failed clean-up only leaves old strikes to expire by themselves
