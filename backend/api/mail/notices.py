"""The e-mails an action sends. Ticket::postReply() is the first: the agent's answer goes to the user and the collaborators."""

import html
import json
import logging
from datetime import UTC
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from django.conf import settings

from osticket.models import (
    Attachment,
    Config,
    Department,
    Email,
    EmailTemplate,
    EmailTemplateGroup,
    FormEntryValue,
    Staff,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    Ticket,
    TicketCdata,
)

from .. import files
from . import smtp
from .messageid import access_token, message_id
from .render import NameValue, Raw, render
from .secrets import SecretMissing
from .text import html_to_text

log = logging.getLogger("api.mail")
COLLAB_ACTIVE = 0x1


def config(key: str, default: str = "") -> str:
    value = Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first()
    return default if value is None else value


def company() -> dict:
    rows = FormEntryValue.objects.filter(entry__object_type="C").values_list("field__name", "value")
    return {name: (value or "") for name, value in rows}


def template_for(dept: Department | None, code: str) -> EmailTemplate | None:
    group_id = (dept.tpl_id if dept and dept.tpl_id else None) or int(config("default_template_id", "0") or 0)
    group = EmailTemplateGroup.objects.filter(pk=group_id).first()
    return EmailTemplate.objects.filter(tpl=group, code_name=code).first() if group else None


def sending_address(dept: Department | None) -> Email | None:
    if dept and dept.email_id and (found := Email.objects.filter(pk=dept.email_id).first()):
        return found
    return Email.objects.filter(pk=int(config("default_email_id", "0") or 0)).first()


def ticket_link(ticket: Ticket, owner, *, with_token: bool) -> str:
    base = config("helpdesk_url").rstrip("/")
    if with_token and config("allow_auth_tokens", "0") not in ("0", ""):
        created = ticket.created.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        token = access_token(owner=True, user_id=owner.pk, ticket_id=ticket.pk, ticket_created=created)
        return f"{base}/view.php?auth={token}"
    return f"{base}/view.php?id={ticket.pk}"


def recipients_of(ticket: Ticket, thread: Thread, who: str):
    """Ticket::getRecipients(): the owner (To) and the active collaborators (Cc); `who` is all, user or none."""
    owner = ticket.user
    if who == "none" or owner is None or owner.default_email is None:
        return None, [], []
    to = [(owner.name, owner.default_email.address)]
    cc = []
    if who == "all":
        for c in ThreadCollaborator.objects.filter(thread=thread).select_related("user", "user__default_email"):
            if c.flags & COLLAB_ACTIVE and c.user and c.user.default_email:
                cc.append((c.user.name, c.user.default_email.address))
    return owner, to, cc


def recipient_map(ticket: Ticket, thread: Thread, who: str) -> dict | None:
    """MailingList::getEmailAddresses(), the JSON osTicket keeps on a reply: {"to": {user id: "Name <address>"},
    "cc": {collaborator id: "Name <address>"}}; None when nobody is addressed."""
    owner = ticket.user
    if who not in ("all", "user") or owner is None or owner.default_email is None:
        return None
    out = {"to": {str(owner.pk): f"{owner.name} <{owner.default_email.address}>"}}
    if who == "all":
        cc = {str(c.pk): f"{c.user.name} <{c.user.default_email.address}>"
              for c in ThreadCollaborator.objects.filter(thread=thread).select_related("user", "user__default_email")
              if c.flags & COLLAB_ACTIVE and c.user and c.user.default_email}
        if cc:
            out["cc"] = cc
    return out


def entry_html(entry: ThreadEntry) -> Raw:
    if entry.format == "text":
        return Raw(f'<div style="white-space:pre-wrap">{entry.body}</div>')
    return Raw(entry.body)


def staff_extra(staff: Staff) -> dict:
    try:
        data = json.loads(staff.extra) if staff.extra else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def full_name(staff: Staff) -> str:
    return " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username


def ticket_scope(ticket: Ticket, owner, staff: Staff, owner_email: str, dept, cdata) -> dict:
    """The variables most templates and canned responses use: %{ticket.*}, %{staff.*}, %{company.*}."""
    return {
        "company": company(),
        "staff": {"name": NameValue(full_name(staff)), "email": staff.email or "", "phone": staff.phone or ""},
        "poster": {"name": NameValue(full_name(staff))},
        "ticket": {
            "id": ticket.pk, "number": ticket.number or "", "subject": (cdata.subject if cdata else "") or "",
            "name": NameValue(owner.name if owner else ""), "email": owner_email,
            "status": ticket.status.name if ticket.status else "", "dept": {"name": dept.name if dept else ""},
            "source": ticket.source or "",
        },
    }


def send_reply(ticket: Ticket, entry: ThreadEntry, staff: Staff, *, signature: str, reply_to: str) -> bool:
    """Returns True when a message was handed to an SMTP server. Never raises: the reply is stored either way."""
    return _safely("Reply", ticket, lambda: _deliver(
        ticket, entry.thread, "ticket.reply", entry, staff, signature=signature, reply_to=reply_to,
        scope_extra={"response": entry_html(entry)}, attachments_of=[entry]))


def send_new_ticket_notice(ticket: Ticket, message: ThreadEntry, response: ThreadEntry | None, staff: Staff, *,
                           signature: str, reply_to: str = "all") -> bool:
    """The "ticket.notice" mail an agent's new ticket sends to the requester (Ticket::open(), *Notify on new staff
    ticket*): the first message and, when there is one, the first reply."""
    extra = {"message": entry_html(message), "response": entry_html(response) if response else Raw("")}
    return _safely("New ticket notice", ticket, lambda: _deliver(
        ticket, message.thread, "ticket.notice", message, staff, signature=signature, reply_to=reply_to,
        scope_extra=extra, attachments_of=[e for e in (message, response) if e]))


def _safely(what: str, ticket: Ticket, send) -> bool:
    if not settings.OST_MAIL_ENABLED:
        return False
    try:
        return send()
    except (SecretMissing, smtp.Unsupported) as exc:
        log.error("%s of ticket %s not mailed: %s", what, ticket.pk, exc)
    except Exception:  # noqa: BLE001 - a mail problem must never undo what was stored
        log.exception("%s of ticket %s not mailed", what, ticket.pk)
    return False


def _deliver(ticket: Ticket, thread: Thread, template_code: str, entry: ThreadEntry, staff: Staff, *, signature: str,
             reply_to: str, scope_extra: dict, attachments_of: list[ThreadEntry]) -> bool:
    owner, to, cc = recipients_of(ticket, thread, reply_to)
    if not to:
        return False
    dept = ticket.dept
    sender = sending_address(dept)
    template = template_for(dept, template_code)
    if sender is None or template is None:
        log.error("Ticket %s not mailed: no sending address or no %s template", ticket.pk, template_code)
        return False
    from_name = sender.name
    kind = staff_extra(staff).get("default_from_name")
    if kind == "mine" and config("hide_staff_name", "0") in ("0", ""):
        from_name = full_name(staff)
    elif kind == "dept" and dept and dept.ispublic:
        from_name = dept.name
    sig = ""
    if signature == "mine":
        sig = staff.signature or ""
    elif signature == "dept" and dept and dept.ispublic:
        sig = dept.signature or ""
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    has_collabs = bool(cc) or ThreadCollaborator.objects.filter(thread=thread).exists()
    token_ok = (not has_collabs) or (len(to) + len(cc) == 1)
    scope = ticket_scope(ticket, owner, staff, to[0][1], dept, cdata)
    scope.update({
        "recipient": {"name": NameValue(owner.name), "ticket_link": ticket_link(ticket, owner, with_token=token_ok)},
        "signature": Raw(sig),
        **scope_extra,
    })
    subject = render(template.subject, scope, is_html=False)
    body = render(template.body, scope, is_html=True)
    mid = message_id(sender.email, utype="M", user_id=0, entry_id=entry.pk, thread_id=thread.pk)
    separator = ""
    if config("strip_quoted_reply", "0") not in ("0", ""):
        separator = html.escape(config("reply_separator")) + "<br/><br/>"
    body = f'<div style="display:none"\n class="mid-{mid}">{separator}</div>{body}'
    message = EmailMessage()
    message["From"] = formataddr((from_name, sender.email))
    message["To"] = ", ".join(formataddr((n, a)) for n, a in to)
    if cc:
        message["Cc"] = ", ".join(formataddr((n, a)) for n, a in cc)
    message["Subject"] = " ".join(subject.split())
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = f"<{mid}>"
    message["X-Mailer"] = "osTicket Mailer"
    message.set_content(html_to_text(body) + f"\nRef-Mid: {mid}\n")
    if config("enable_richtext", "1") not in ("0", ""):
        message.add_alternative(body, subtype="html")
    if config("email_attachments", "1") not in ("0", ""):
        for att in Attachment.objects.filter(type="H", object_id__in=[e.pk for e in attachments_of], inline=0).select_related("file"):
            mime, _, sub = (att.file.type or "application/octet-stream").partition("/")
            message.add_attachment(files.content(att.file), maintype=mime or "application", subtype=sub or "octet-stream",
                                   filename=att.name or att.file.name)
    return smtp.send(sender.pk, message, [a for _, a in to + cc], sender.email)
