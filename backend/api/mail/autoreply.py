import json
import logging
from email.message import EmailMessage
from email.utils import formataddr, formatdate, getaddresses

from osticket.models import Attachment, Email, Ticket, TicketCdata, User

from .. import files, syslog
from . import alerts, language, smtp
from .messageid import message_id
from .notices import (
    ThreadEntry,
    _safely,
    add_pictures,
    config,
    entry_html,
    sending_address,
    system_actor,
    template_for,
    ticket_link,
    ticket_scope,
)
from .render import NameValue, Raw, render
from .text import html_to_text

log = logging.getLogger("api.autoreply")


def _from_address(ticket: Ticket) -> Email | None:
    dept = ticket.dept
    if dept and dept.autoresp_email_id and (found := Email.objects.filter(pk=dept.autoresp_email_id).first()):
        return found
    return sending_address(dept)


def _send(ticket: Ticket, code: str, recipient: User, entry: ThreadEntry | None, *, incoming: dict,
          response: ThreadEntry | None = None) -> bool:
    dept = ticket.dept
    sender = sending_address(dept) if response else _from_address(ticket)
    lang = language.of_user(recipient.pk)
    template = template_for(dept, code, lang)
    if sender is None or template is None or recipient.default_email is None:
        return False
    address = recipient.default_email.address
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    scope = ticket_scope(ticket, ticket.user, system_actor(), address, dept, cdata, lang)
    scope.update({
        "recipient": {"name": NameValue(recipient.name), "ticket_link": ticket_link(ticket, recipient, with_token=True)},
        "signature": Raw((dept.signature or "") if dept and dept.ispublic else ""),
        "message": entry_html(entry) if entry else Raw(""),
    })
    if response:
        scope["response"] = entry_html(response)
    body = render(template.body, scope, is_html=True)
    mid = message_id(sender.email, utype="U", user_id=recipient.pk, entry_id=entry.pk if entry else 0,
                     thread_id=entry.thread_id if entry else 0)
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = formataddr((recipient.name, address))
    message["Subject"] = " ".join(render(template.subject, scope, is_html=False).split())
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = f"<{mid}>"
    message["X-Mailer"] = "osTicket Mailer"
    message["Auto-Submitted"] = "auto-replied"
    message["Precedence"] = "auto_reply"
    message["X-Auto-Response-Suppress"] = "DR, RN, NRN, OOF, AutoReply"
    if incoming.get("mid"):
        message["In-Reply-To"] = incoming["mid"]
        message["References"] = " ".join(filter(None, [incoming.get("references"), incoming["mid"]]))
    message.set_content(html_to_text(body) + f"\nRef-Mid: {mid}\n")
    message.add_alternative(body, subtype="html")
    if response:
        if config("email_attachments", "1") not in ("0", ""):
            for att in Attachment.objects.filter(type="H", object_id=response.pk, inline=0).select_related("file"):
                mime, _, sub = (att.file.type or "application/octet-stream").partition("/")
                message.add_attachment(files.content(att.file), maintype=mime or "application",
                                       subtype=sub or "octet-stream", filename=att.name or att.file.name)
        add_pictures(message, [response.pk])
    return smtp.send(sender.pk, message, [address], sender.email)


def canned_reply(ticket: Ticket, message: ThreadEntry, response: ThreadEntry, incoming: dict) -> bool:
    if ticket.user is None:
        return False
    return _safely("Canned auto-reply", ticket, lambda: _send(
        ticket, "ticket.autoreply", ticket.user, message, incoming=incoming, response=response))


def new_ticket(ticket: Ticket, entry: ThreadEntry, incoming: dict) -> bool:
    dept = ticket.dept
    if config("ticket_autoresponder", "0") in ("0", "") or dept is None or not dept.ticket_auto_response or ticket.user is None:
        return False
    return _safely("Auto-reply", ticket, lambda: _send(ticket, "ticket.autoresp", ticket.user, entry, incoming=incoming))


def new_message(ticket: Ticket, entry: ThreadEntry, sender: User, incoming: dict) -> bool:
    dept = ticket.dept
    if config("message_autoresponder", "0") in ("0", "") or dept is None or not dept.message_auto_response:
        return False
    return _safely("Auto-reply", ticket, lambda: _send(ticket, "message.autoresp", sender, entry, incoming=incoming))


def filter_emails(outcome, ticket: Ticket, name: str, address: str) -> None:
    """The "Send an Email" filter action: recipients may hold %{user}; the subject and message take ticket variables."""
    for _flt, actions in outcome.matched:
        for action in actions:
            if action.type == "email":
                _safely("Filter e-mail", ticket, lambda action=action: _filter_email(action, ticket, name, address))


def _filter_email(action, ticket: Ticket, name: str, address: str) -> bool:
    try:
        cfg = json.loads(action.configuration or "{}")
    except ValueError:
        return False
    sender = Email.objects.filter(pk=int(cfg["from"])).first() if str(cfg.get("from") or "").isdigit() else None
    sender = sender or sending_address(ticket.dept)
    recipients = [a for _, a in getaddresses([(cfg.get("recipients") or "").replace("%{user}", formataddr((name, address)))]) if "@" in a]
    if sender is None or not recipients:
        return False
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    sent = False
    for to in recipients:
        scope = ticket_scope(ticket, ticket.user, system_actor(), address, ticket.dept, cdata)
        scope["recipient"] = {"name": NameValue(to)}
        message = EmailMessage()
        message["From"] = formataddr((sender.name, sender.email))
        message["To"] = to
        message["Subject"] = " ".join(render(cfg.get("subject") or "", scope, is_html=False).split())
        message["Date"] = formatdate(localtime=False)
        message["X-Mailer"] = "osTicket Mailer"
        body = render(cfg.get("message") or "", scope, is_html=True)
        message.set_content(html_to_text(body))
        message.add_alternative(body, subtype="html")
        sent = smtp.send(sender.pk, message, [to], sender.email) or sent
    return sent


def open_limit(ticket: Ticket, owner: User, limit: int, *, send_notice: bool) -> None:
    """Ticket::onOpenLimit(): the requester just reached the most open tickets allowed. Always a warning in the system log
    (and a mail to the admin); with "Overlimit notice" on, the requester is told too and the admin gets a second note."""
    address = owner.default_email.address if owner.default_email else ""
    syslog.warning(f"Maximum Open Tickets Limit ({address})", f"Maximum open tickets ({limit}) reached for {address}")
    if not send_notice or config("overlimit_notice_active", "0") in ("0", ""):
        return
    _safely("Overlimit notice", ticket, lambda: _send(ticket, "ticket.overlimit", owner, None, incoming={}))
    count = Ticket.objects.filter(user=owner, status__state="open").count()
    alerts.alert_admin("Overlimit Notice", f"Maximum open tickets reached for {address}.\nOpen tickets: {count}\n"
                       f"Max allowed: {limit}\n\nNotice sent to the user.")


def check_open_limit(ticket: Ticket, owner: User, *, send_notice: bool) -> None:
    """After a ticket is created: Ticket::create() notices when the owner has just reached the limit (not when over it)."""
    limit = int(config("max_open_tickets", "0") or 0)
    if limit > 0 and Ticket.objects.filter(user=owner, status__state="open").count() == limit:
        open_limit(ticket, owner, limit, send_notice=send_notice)
