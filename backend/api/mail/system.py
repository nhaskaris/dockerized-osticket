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
from .notices import config, full_name
from .render import NameValue, render
from .text import html_to_text

log = logging.getLogger("api.mail")


def base_url() -> str:
    return config("helpdesk_url").rstrip("/")


def send_template(staff: Staff, content_type: str, extra: dict) -> bool:
    """Render the page template of this type for the agent and send it from the alert (or default) address."""
    sender = alert_sender()
    template = (Content.objects.filter(type=content_type, isactive=1).first()
                or Content.objects.filter(type=content_type).first())
    if not settings.OST_MAIL_ENABLED or sender is None or template is None or not staff.email:
        log.error("The %s mail to agent %s was not sent: no mail sending, address or template", content_type, staff.pk)
        return False
    who = NameValue(full_name(staff))
    scope = {"url": base_url(), "staff": {"name": who}, "recipient": {"name": who}, **extra}
    body = render(template.body, scope, is_html=True)
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = formataddr((full_name(staff), staff.email))
    message["Subject"] = " ".join(render(template.name, scope, is_html=False).split())
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = f"<{message_id(sender.email, utype='S', user_id=staff.pk, entry_id=0, thread_id=0)}>"
    message["X-Mailer"] = "osTicket Mailer"
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(html_to_text(body))
    message.add_alternative(body, subtype="html")
    return smtp.send(sender.pk, message, [staff.email], sender.email)
