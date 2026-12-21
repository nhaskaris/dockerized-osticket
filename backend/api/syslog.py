"""osTicket::log(): a row in the system log (Admin Panel > Dashboard > System Logs), and a mail to the admin when asked."""

import html
import logging

from django.utils import timezone

from osticket.models import Config, Syslog

log = logging.getLogger("api.syslog")
LEVELS = {"Error": 1, "Warning": 2, "Debug": 3}


def level_allowed(name: str) -> bool:
    """The configured log level (1 errors, 2 warnings, 3 everything) must reach the level of the entry."""
    raw = Config.objects.filter(namespace="core", key="log_level").values_list("value", flat=True).first()
    return int(raw) >= LEVELS[name] if raw and raw.isdigit() else LEVELS[name] <= 2


def write(level: str, title: str, text: str, *, alert: bool = True) -> bool:
    if not level_allowed(level):
        return False
    from .mail import alerts  # late: the mail package imports this module's callers

    now = timezone.now()
    try:
        Syslog.objects.create(log_type=level, title=html.escape(title, quote=False)[:255], log=html.escape(text, quote=False),
                              logger="", ip_address="", created=now, updated=now)
    except Exception:  # noqa: BLE001 - a log that cannot be written must not stop the work
        log.exception("could not write the system log entry %r", title)
    if alert:
        alerts.alert_admin(title, text)
    return True


def warning(title: str, text: str, *, alert: bool = True) -> bool:
    return write("Warning", title, text, alert=alert)
