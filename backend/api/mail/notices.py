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
    File,
    FormEntryValue,
    Staff,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    Ticket,
    TicketCdata,
)

from .. import content_i18n, files
from ..i18n import N_
from ..profile import signature_pictures
from ..stock_templates import stock
from . import language, smtp, variables
from .messageid import access_token, message_id
from .render import NameValue, Raw, render
from .secrets import SecretMissing
from .text import html_to_text

log = logging.getLogger("api.mail")
COLLAB_ACTIVE = 0x1


def system_actor() -> Staff:
    return Staff(pk=0, username="SYSTEM", firstname="SYSTEM", lastname="", email="", isactive=True, onvacation=False, isadmin=True)


def config(key: str, default: str = "") -> str:
    value = Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first()
    return default if value is None else value


def company() -> dict:
    rows = FormEntryValue.objects.filter(entry__object_type="C").values_list("field__name", "value")
    return {name: (value or "") for name, value in rows}


def _in_language(lang: str, group: EmailTemplateGroup) -> EmailTemplateGroup:
    """The department's set when it is already in this language (or nothing else is), else an active set that is."""
    wanted = lang.replace("-", "_").lower()
    base = wanted.split("_")[0]
    if (group.lang or "").replace("-", "_").lower().split("_")[0] == base:
        return group
    others = [g for g in EmailTemplateGroup.objects.filter(isactive=1).order_by("pk")
              if (g.lang or "").replace("-", "_").lower().split("_")[0] == base]
    return next((g for g in others if g.lang.replace("-", "_").lower() == wanted), others[0] if others else group)


def template_for(dept: Department | None, code: str, lang: str = "") -> EmailTemplate | None:
    group_id = (dept.tpl_id if dept and dept.tpl_id else None) or int(config("default_template_id", "0") or 0)
    group = EmailTemplateGroup.objects.filter(pk=group_id).first()
    if group is not None and lang:
        group = _in_language(lang, group)
    if group is None:
        return None
    saved = EmailTemplate.objects.filter(tpl=group, code_name=code).first()
    if saved or not (texts := stock(group.lang, code)):
        return saved
    return EmailTemplate(tpl=group, code_name=code, subject=texts[0], body=texts[1])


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


def dept_name(dept, lang: str) -> str:
    return content_i18n.phrase_in(lang, "dept.name", dept.pk, dept.name) if dept else ""


def ticket_scope(ticket: Ticket, owner, staff: Staff, owner_email: str, dept, cdata, lang: str = "") -> dict:
    base = config("helpdesk_url").rstrip("/")
    return {
        "url": base,
        "company": company(),
        "staff": {"name": NameValue(full_name(staff)), "email": staff.email or "", "phone": staff.phone or ""},
        "poster": {"name": NameValue(full_name(staff))},
        "ticket": {
            **variables.answers(ticket),
            **variables.ticket(ticket, owner, cdata, base, lang),
            "id": ticket.pk, "number": ticket.number or "", "subject": (cdata.subject if cdata else "") or "",
            "name": NameValue(owner.name if owner else ""), "email": owner_email,
            "status": content_i18n.phrase_in(lang, "status.value", ticket.status.pk, ticket.status.name) if ticket.status else "",
            "dept": {"name": dept_name(dept, lang),
                     "manager": {"name": NameValue(full_name(dept.manager) if dept and dept.manager_id else "")}},
            "source": ticket.source or "", "staff_link": f"{base}/scp/tickets.php?id={ticket.pk}",
        },
    }


def send_reply(ticket: Ticket, entry: ThreadEntry, staff: Staff, *, signature: str, reply_to: str) -> bool:
    """Returns True when a message was handed to an SMTP server. Never raises: the reply is stored either way."""
    return _safely("Reply", ticket, lambda: _deliver(
        ticket, entry.thread, "ticket.reply", entry, staff, signature=signature, reply_to=reply_to,
        scope_extra={"response": entry_html(entry)}, attachments_of=[entry]))


def send_new_ticket_notice(ticket: Ticket, message: ThreadEntry, response: ThreadEntry | None, staff: Staff, *,
                           signature: str, reply_to: str = "all") -> bool:
    extra = {"message": entry_html(message), "response": entry_html(response) if response else Raw("")}
    return _safely("New ticket notice", ticket, lambda: _deliver(
        ticket, message.thread, "ticket.notice", message, staff, signature=signature, reply_to=reply_to,
        scope_extra=extra, attachments_of=[e for e in (message, response) if e]))


def collaborator_message_notice(ticket: Ticket, entry: ThreadEntry, origin: str, *, alerts: bool = True,
                                autorespond: bool = True) -> bool:
    """The check in Ticket::postMessage(): "Notify collaborators on a new message" is on, and the message did not
    arrive by e-mail (the sender's own mail program already copied the collaborators)."""
    if not (alerts and autorespond) or config("message_autoresponder_collabs", "0") in ("0", "") or origin.lower() == "email":
        return False
    return notify_collaborators(ticket, entry)


def notify_collaborators(ticket: Ticket, entry: ThreadEntry, *, signature: str = "") -> bool:
    """Ticket::notifyCollaborators(): tell the owner and the collaborators, except the person who wrote it, about a message
    ("ticket.activity.notice"). Never raises."""
    return _safely("Collaborator notice", ticket, lambda: _notify_collaborators(ticket, entry, signature))


def _already_addressed(entry: ThreadEntry) -> set[str]:
    try:
        data = json.loads(entry.recipients or "{}")
    except ValueError:
        return set()
    found = set()
    for group in (data.values() if isinstance(data, dict) else []):
        for text in (group.values() if isinstance(group, dict) else []):
            found.add(text.rsplit("<", 1)[-1].strip(" >").lower())
    return found


def _notify_collaborators(ticket: Ticket, entry: ThreadEntry, signature: str) -> bool:
    thread, dept, owner = entry.thread, ticket.dept, ticket.user
    if owner is None or owner.default_email is None:
        return False
    lang = language.of_user(owner.pk) if owner.pk != entry.user_id else ""
    sender, template = sending_address(dept), template_for(dept, "ticket.activity.notice", lang)
    if sender is None or template is None:
        log.error("Ticket %s: collaborators not told: no sending address or no ticket.activity.notice template", ticket.pk)
        return False
    poster = entry.user
    poster_address = (poster.default_email.address if poster and poster.default_email else "").lower()
    skip = _already_addressed(entry)
    to = [] if owner.pk == entry.user_id else [(owner.name, owner.default_email.address)]
    cc = [(c.user.name, c.user.default_email.address)
          for c in ThreadCollaborator.objects.filter(thread=thread).select_related("user", "user__default_email")
          if c.flags & COLLAB_ACTIVE and c.user and c.user.default_email and c.user_id != entry.user_id]
    if not to and not cc:
        return True
    owner_address = owner.default_email.address.lower()
    greet_owner = owner_address != poster_address and owner_address not in skip
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    scope = ticket_scope(ticket, owner, system_actor(), owner.default_email.address, dept, cdata, lang)
    scope.update({
        "poster": {"name": NameValue((poster.name if poster else "") or language.word(lang, N_("A collaborator")))},
        "message": entry_html(entry),
        "signature": Raw(signature),
        "recipient": {"name": NameValue(owner.name if greet_owner else language.word(lang, N_("Collaborator"))),
                      "ticket_link": ticket_link(ticket, owner, with_token=len(to) + len(cc) == 1)},
    })
    mid = message_id(sender.email, utype="M", user_id=0, entry_id=entry.pk, thread_id=thread.pk)
    body = f'<div style="display:none"\n class="mid-{mid}"></div>' + render(template.body, scope, is_html=True)
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = ", ".join(formataddr(a) for a in (to or cc))
    if to and cc:
        message["Cc"] = ", ".join(formataddr(a) for a in cc)
    message["Subject"] = " ".join(render(template.subject, scope, is_html=False).split())
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = f"<{mid}>"
    message["X-Mailer"] = "osTicket Mailer"
    message.set_content(html_to_text(body) + f"\nRef-Mid: {mid}\n")
    if config("enable_richtext", "1") not in ("0", ""):
        message.add_alternative(body, subtype="html")
    if config("email_attachments", "1") not in ("0", ""):
        for att in Attachment.objects.filter(type="H", object_id=entry.pk, inline=0).select_related("file"):
            mime, _, sub = (att.file.type or "application/octet-stream").partition("/")
            message.add_attachment(files.content(att.file), maintype=mime or "application", subtype=sub or "octet-stream",
                                   filename=att.name or att.file.name)
    add_pictures(message, [entry.pk])
    return smtp.send(sender.pk, message, [a for _, a in to + cc], sender.email)


def add_pictures(message: EmailMessage, entry_ids: list[int], more: list[File] | tuple = ()) -> None:
    """The pictures the text shows as cid:<key> travel with the HTML part."""
    html = message.get_body(("html",))
    if html is None:
        return
    text = html.get_content()
    shown = Attachment.objects.filter(type="H", object_id__in=entry_ids, inline=1).select_related("file")
    pictures = {a.file.key: (a.file, a.name or a.file.name) for a in shown} | {f.key: (f, f.name) for f in more}
    for key, (file, name) in pictures.items():
        if f"cid:{key}" not in text:
            continue
        mime, _, sub = (file.type or "application/octet-stream").partition("/")
        html.add_related(files.content(file), maintype=mime, subtype=sub or "octet-stream", cid=f"<{key}>",
                         disposition="inline", filename=name)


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
    lang = language.of_user(owner.pk)
    sender = sending_address(dept)
    template = template_for(dept, template_code, lang)
    if sender is None or template is None:
        log.error("Ticket %s not mailed: no sending address or no %s template", ticket.pk, template_code)
        return False
    from_name = sender.name
    kind = staff_extra(staff).get("default_from_name")
    if kind == "mine" and config("hide_staff_name", "0") in ("0", ""):
        from_name = full_name(staff)
    elif kind == "dept" and dept and dept.ispublic:
        from_name = dept_name(dept, lang)
    sig = ""
    if signature == "mine":
        sig = staff.signature or ""
    elif signature == "dept" and dept and dept.ispublic:
        sig = dept.signature or ""
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    has_collabs = bool(cc) or ThreadCollaborator.objects.filter(thread=thread).exists()
    token_ok = (not has_collabs) or (len(to) + len(cc) == 1)
    scope = ticket_scope(ticket, owner, staff, to[0][1], dept, cdata, lang)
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
    add_pictures(message, [e.pk for e in attachments_of], signature_pictures(sig) if signature == "mine" else [])
    return smtp.send(sender.pk, message, [a for _, a in to + cc], sender.email)
