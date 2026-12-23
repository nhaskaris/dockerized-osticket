import json
import logging
import secrets
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import timedelta
from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone

from osticket.models import (
    Attachment,
    FormEntry,
    FormEntryValue,
    HelpTopic,
    Ticket,
    TicketCdata,
    TicketPriority,
    Webhook,
    WebhookDelivery,
)

from . import plugins
from .hooks import after_commit
from .i18n.current import tr
from .mail.notices import config

log = logging.getLogger("api.webhooks")

EVENT_COLUMNS = {
    "ticket.created": "event_new_ticket",
    "ticket.closed": "event_ticket_closed",
    "staff.reply": "event_staff_reply",
    "client.reply": "event_client_reply",
    "staff.note": "event_staff_note",
}
RETRY_DELAYS = [60, 300, 900, 3600, 21600]
RETRY_BATCH = 10
DELIVERY_TTL_DAYS = 30

_state = threading.local()


def hold() -> None:
    _state.depth = getattr(_state, "depth", 0) + 1
    _state.closed = getattr(_state, "closed", {})


@contextmanager
def held():
    hold()
    try:
        yield
    except BaseException:
        _state.depth = max(getattr(_state, "depth", 1) - 1, 0)
        if not _state.depth:
            _state.closed = {}
        raise
    else:
        release()


def release() -> None:
    depth = getattr(_state, "depth", 0)
    if depth > 1:
        _state.depth = depth - 1
        return
    _state.depth = 0
    held, _state.closed = getattr(_state, "closed", {}), {}
    for ticket_id in held:
        ticket = Ticket.objects.filter(pk=ticket_id).select_related("status").first()
        if ticket and ticket.status.state == "closed":
            send("ticket.closed", ticket)


def topic_ids(raw) -> list[int]:
    return sorted({int(i) for i in str(raw or "").split(",") if i.strip().isdigit() and int(i)})


PLUGIN_EVENTS = {"ticket.created": "ticket.created", "ticket.closed": "ticket.closed", "staff.reply": "reply.posted",
                 "client.reply": "message.posted", "staff.note": "note.posted"}


def send(event: str, ticket: Ticket, entry=None) -> None:
    if event not in EVENT_COLUMNS:
        return
    if event == "ticket.closed" and getattr(_state, "depth", 0):
        _state.closed[ticket.pk] = True
        return
    ticket_id, entry_id = ticket.pk, entry.pk if entry is not None else None
    plugins.emit(PLUGIN_EVENTS[event], ticket_id, entry_id)
    after_commit(lambda: _dispatch(event, ticket_id, entry_id))


def _dispatch(event: str, ticket_id: int, entry_id: int | None) -> None:
    ticket = Ticket.objects.filter(pk=ticket_id).select_related("status", "topic", "user").first()
    hooks = [w for w in Webhook.objects.filter(status=1, **{EVENT_COLUMNS[event]: 1})
             if not topic_ids(w.topic_ids) or (ticket and ticket.topic_id in topic_ids(w.topic_ids))]
    if ticket is None or not hooks:
        return
    entry = None
    if entry_id:
        from osticket.models import ThreadEntry
        entry = ThreadEntry.objects.filter(pk=entry_id).first()
    payload = build_payload(event, ticket, entry)
    for hook in hooks:
        payload["delivery_id"] = secrets.token_hex(8)
        result = fire(hook, payload, 1)
        if not result["ok"]:
            queue_retry(hook, event, ticket.pk, payload, result)


def build_payload(event: str, ticket: Ticket, entry) -> dict:
    base = config("helpdesk_url").rstrip("/") + "/" if config("helpdesk_url") else ""
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    priority = None
    if cdata and cdata.priority and str(cdata.priority).isdigit():
        priority = TicketPriority.objects.filter(pk=int(cdata.priority)).values_list("priority_desc", flat=True).first()
    payload = {
        "event": event, "ticket_id": ticket.pk, "number": ticket.number or "", "subject": (cdata.subject if cdata else "") or "",
        "status": ticket.status.name, "priority": priority or "Normal", "source": ticket.source or "", "topic_id": ticket.topic_id or 0,
        "topic": topic_name(ticket.topic) if ticket.topic_id else None,
        "link": f"{base}scp/tickets.php?id={ticket.pk}" if base else "", "timestamp": int(timezone.now().timestamp()),
    }
    if entry is not None:
        body = "" if entry.body == "-" else entry.body
        payload.update({
            "title": entry.title or "", "message": body, "poster": entry.poster or "",
            "poster_type": "Staff" if entry.staff_id else "User", "staff_id": entry.staff_id or 0,
            "attachments": attachments_of(ticket, entry, base),
        })
    if event == "ticket.created":
        payload["forms"] = forms_of(ticket)
    return payload


def topic_name(topic: HelpTopic) -> str:
    names, seen = [], set()
    while topic and topic.pk not in seen:
        seen.add(topic.pk)
        names.append(topic.topic)
        topic = HelpTopic.objects.filter(pk=topic.topic_pid_id).first() if topic.topic_pid_id else None
    return " / ".join(reversed(names))


def attachments_of(ticket: Ticket, entry, base: str) -> list[dict]:
    rows = []
    for att in Attachment.objects.filter(type="H", object_id=entry.pk).select_related("file"):
        rows.append({
            "id": att.file_id, "name": att.name or att.file.name, "size": att.file.size, "type": att.file.type,
            "inline": bool(att.inline), "download_url": f"{base}api/tickets/{ticket.pk}/attachments/{att.file_id}" if base else "",
        })
    return rows


def forms_of(ticket: Ticket) -> list[dict]:
    forms = []
    for entry in FormEntry.objects.filter(object_type="T", object_id=ticket.pk).select_related("form").order_by("sort"):
        fields = [{"id": v.field_id, "name": v.field.name, "label": v.field.label, "type": v.field.type, "value": v.value or ""}
                  for v in FormEntryValue.objects.filter(entry=entry).select_related("field").order_by("field__sort")]
        forms.append({"id": entry.form_id, "title": entry.form.title, "fields": fields})
    return forms


def fire(hook, payload: dict, attempt: int) -> dict:
    url, headers_text, timeout = hook.url, hook.headers, hook.timeout or 5
    if urlparse(url).scheme not in ("http", "https"):
        return {"ok": False, "code": 0, "error": tr("Only http and https URLs are used")}
    headers = {
        "Content-Type": "application/json", "User-Agent": "osTicket-Webhook/1.0", "X-Webhook-Event": payload["event"],
        "X-Webhook-Delivery": payload["delivery_id"], "X-Webhook-Attempt": str(attempt),
    }
    for line in (headers_text or "").split("\n"):
        name, sep, value = line.strip().partition(":")
        if sep and name.strip():
            headers[name.strip()] = value.strip()
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")  # noqa: S310
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=int(timeout)) as response:  # noqa: S310
            code = response.status
    except urllib.error.HTTPError as exc:
        code = exc.code
    except (urllib.error.URLError, OSError) as exc:
        return {"ok": False, "code": 0, "error": str(getattr(exc, "reason", exc))[:255] or "No response"}
    return {"ok": 200 <= code < 300, "code": code, "error": f"HTTP {code}" if code else tr("No response")}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def retry_delay(attempts: int) -> int:
    return RETRY_DELAYS[min(max(attempts, 1), len(RETRY_DELAYS)) - 1]


def queue_retry(hook, event: str, ticket_id: int, payload: dict, result: dict) -> None:
    if hook.max_retries < 1:
        return
    now = timezone.now()
    WebhookDelivery.objects.create(
        webhook=hook, event=event, ticket_id=ticket_id, payload=json.dumps(payload), status="pending", attempts=1,
        response_code=result["code"], last_error=result["error"][:255], next_attempt=now + timedelta(seconds=retry_delay(1)),
        created=now, updated=now)


def process_retries() -> int:
    now = timezone.now()
    due = list(WebhookDelivery.objects.filter(status="pending", next_attempt__lte=now).order_by("next_attempt")[:RETRY_BATCH])
    for row in due:
        _retry(row)
    WebhookDelivery.objects.filter(status__in=("success", "failed"), updated__lt=now - timedelta(days=DELIVERY_TTL_DAYS)).delete()
    return len(due)


@transaction.atomic
def _claim(row: WebhookDelivery) -> bool:
    return bool(WebhookDelivery.objects.filter(pk=row.pk, status="pending", next_attempt=row.next_attempt)
                .update(next_attempt=timezone.now() + timedelta(minutes=10)))


def _retry(row: WebhookDelivery) -> None:
    hook = Webhook.objects.filter(pk=row.webhook_id).first()
    now = timezone.now()
    if hook is None or not hook.status:
        WebhookDelivery.objects.filter(pk=row.pk).update(status="failed", updated=now, last_error="Webhook disabled")
        return
    if not _claim(row):
        return
    attempt = row.attempts + 1
    result = fire(hook, json.loads(row.payload), attempt)
    changes = {"updated": now, "attempts": attempt, "response_code": result["code"]}
    if result["ok"]:
        changes.update(status="success", last_error="", next_attempt=None)
    elif attempt > hook.max_retries:
        changes.update(status="failed", next_attempt=None, last_error=result["error"][:255])
    else:
        changes.update(next_attempt=now + timedelta(seconds=retry_delay(attempt)), last_error=result["error"][:255])
    WebhookDelivery.objects.filter(pk=row.pk).update(**changes)

