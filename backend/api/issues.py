"""Issues and system status (class.issue.php): stages, the mail to subscribers and the service health checks."""

import http.client
import json
import logging
import socket
import time
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from osticket.models import IssueService, IssueSubscriber, Service

from . import admin_settings
from .hooks import after_commit
from .mail import smtp
from .mail.alerts import alert_sender
from .mail.notices import config
from .mail.system import base_url

log = logging.getLogger("api.issues")

STAGES = {"investigating": "Investigating", "in_progress": "In Progress", "monitoring": "Monitoring", "resolved": "Resolved"}
SEVERITIES = {"info": "Informational", "minor": "Minor", "major": "Major", "critical": "Critical outage"}
STATES = {"operational": "Operational", "degraded": "Degraded performance", "outage": "Outage"}
CHECK_TYPES = {"": "No check", "http": "Web address (HTTP/HTTPS)", "tcp": "TCP port", "heartbeat": "Heartbeat (the system calls us)"}
CHECK_EVERY = timedelta(minutes=4)


def is_public() -> bool:
    return config("status_public") != "no"


def overall() -> str:
    found = set(Service.objects.values_list("state", flat=True))
    return next((state for state in ("outage", "degraded") if state in found), "operational")


def last_mail() -> dict:
    try:
        found = json.loads(config("notify_last") or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def send_mail(address: str, subject: str, body: str) -> bool:
    """One plain-text mail; the outcome is kept so administrators can see whether notifications leave the server."""
    sender, error = alert_sender(), ""
    if not settings.OST_MAIL_ENABLED or sender is None:
        error = "Mail sending is off or there is no address to send from"
    else:
        message = EmailMessage()
        message["From"] = formataddr((sender.name, sender.email))
        message["To"] = address
        message["Subject"] = " ".join(subject.split())
        message["Date"] = formatdate(localtime=False)
        message["Message-ID"] = make_msgid(domain=sender.email.rpartition("@")[2] or "localhost")
        message["Auto-Submitted"] = "auto-generated"
        message.set_content(body)
        if not smtp.send(sender.pk, message, [address], sender.email):
            error = "The mail system refused the message (see the system logs)"
    note = last_mail()
    note |= {"time": int(time.time()), "ok": int(not error), "error": error,
             "sent": note.get("sent", 0) + (not error), "failed": note.get("failed", 0) + bool(error)}
    admin_settings.write({"notify_last": json.dumps(note)})
    return not error


def subscribers_of(issue_id: int):
    services = IssueService.objects.filter(issue_id=issue_id).values_list("service_id", flat=True)
    everything = Q(issue_id=0, service_id=0)
    return IssueSubscriber.objects.filter(everything | Q(issue_id=issue_id) | Q(service_id__in=list(services)), confirmed=1)


def notify(issue_id: int, subject: str, body: str) -> None:
    """Mail every confirmed subscriber of this issue, of a service it affects, or of everything, once per address."""
    def job():
        sent = set()
        for row in subscribers_of(issue_id).order_by("pk"):
            if row.email in sent:
                continue
            sent.add(row.email)
            send_mail(row.email, subject, f"{body}\n\n{'-' * 24}\n\nDetails: {base_url()}/status.php?id={issue_id}\n"
                                          f"Unsubscribe: {base_url()}/status.php?a=unsub&t={row.token}")

    after_commit(job)


# ---- health checks -------------------------------------------------------------------------------------------

def probe_http(target: str, expect: str) -> tuple[bool, str]:
    url, started = urlsplit(target), time.monotonic()
    kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    connection = None
    try:
        connection = kind(url.hostname, url.port, timeout=6)
        path = (url.path or "/") + (f"?{url.query}" if url.query else "")
        connection.request("GET", path, headers={"User-Agent": "osTicket-status-check", "Range": "bytes=0-1023"})
        code = connection.getresponse().status
    except (OSError, ValueError, http.client.HTTPException) as error:
        return False, str(error) or "No response"
    finally:
        if connection:
            connection.close()
    ok = code == int(expect) or (code == 206 and expect == "200") if expect else 200 <= code < 400
    return ok, f"HTTP {code} in {round((time.monotonic() - started) * 1000)} ms"


def probe_tcp(target: str) -> tuple[bool, str]:
    host, _, port = target.rpartition(":")
    started = time.monotonic()
    try:
        with socket.create_connection((host.strip("[]"), int(port)), timeout=5):
            return True, f"Port open in {round((time.monotonic() - started) * 1000)} ms"
    except (OSError, ValueError, OverflowError) as error:
        return False, str(error) or "Connection failed"


def probe(service: Service) -> tuple[bool, str]:
    if service.check_type == "http":
        return probe_http(service.check_target, service.check_expect)
    if service.check_type == "tcp":
        return probe_tcp(service.check_target)
    if service.check_type == "heartbeat":
        allowed = int(service.check_expect) if service.check_expect.isdigit() else 10
        if not service.last_beat:
            return False, "No heartbeat received yet"
        age = timezone.now() - service.last_beat
        return age <= timedelta(minutes=allowed), f"Last heartbeat {int(age.total_seconds() // 60)} min ago (allowed {allowed})"
    return False, "Unknown check"


def run_check(service: Service) -> None:
    """Run one check and store the result. With `check_auto`, two failures in a row mark the service as down, and a
    pass clears that, but only if the check (not an agent) set it."""
    if not service.check_type:
        return
    ok, message = probe(service)
    now = timezone.now()
    changes = {"check_ok": int(ok), "check_fails": 0 if ok else service.check_fails + 1, "check_msg": message[:250],
               "check_last": now}
    if service.check_auto:
        if not ok and changes["check_fails"] >= 2 and service.state != "outage":
            changes |= {"state": "outage", "auto_state": 1, "updated": now}
        elif ok and service.auto_state:
            changes |= {"state": "operational", "auto_state": 0, "updated": now}
    Service.objects.filter(pk=service.pk).update(**changes)


def run_due_checks() -> int:
    due = Q(check_last__isnull=True) | Q(check_last__lt=timezone.now() - CHECK_EVERY)
    for service in Service.objects.filter(due).exclude(check_type=""):
        run_check(service)
    return 0
