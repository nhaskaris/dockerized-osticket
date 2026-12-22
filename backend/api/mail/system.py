"""Mails the system sends to an agent from one of osTicket's page templates (Admin Panel > Emails > Templates, the
`content` rows such as pwreset-staff and email2fa-staff): the password-reset link and the two-factor code."""

import logging
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from django.conf import settings

from osticket.models import Content, Staff

from . import smtp
from .alerts import alert_sender
from .messageid import message_id
from .notices import company, config, full_name
from .render import NameValue, render
from .text import html_to_text

log = logging.getLogger("api.mail")


def base_url() -> str:
    return config("helpdesk_url").rstrip("/")


def send_template(staff: Staff, content_type: str, extra: dict) -> bool:
    """Render the page template of this type for the agent and send it from the alert (or default) address."""
    scope = {"staff": {"name": NameValue(full_name(staff))}, **extra}
    return _send(content_type, full_name(staff), staff.email, staff.pk, "S", scope)


def send_to_user(user, content_type: str, extra: dict) -> bool:
    """The same for an end user; `user` needs pk, name and email."""
    scope = {"user": {"name": NameValue(user.name)}, **extra}
    return _send(content_type, user.name, user.email, user.pk, "U", scope)


def _send(content_type: str, name: str, address: str, pk: int, utype: str, extra: dict) -> bool:
    sender = alert_sender()
    template = (Content.objects.filter(type=content_type, isactive=1).first()
                or Content.objects.filter(type=content_type).first())
    if not settings.OST_MAIL_ENABLED or sender is None or template is None or not address:
        log.error("The %s mail to %s %s was not sent: no mail sending, address or template", content_type, utype, pk)
        return False
    scope = {"url": base_url(), "company": company(), "recipient": {"name": NameValue(name)}, **extra}
    body = render(template.body, scope, is_html=True)
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = formataddr((name, address))
    message["Subject"] = " ".join(render(template.name, scope, is_html=False).split())
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = f"<{message_id(sender.email, utype=utype, user_id=pk, entry_id=0, thread_id=0)}>"
    message["X-Mailer"] = "osTicket Mailer"
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(html_to_text(body))
    message.add_alternative(body, subtype="html")
    return smtp.send(sender.pk, message, [address], sender.email)
