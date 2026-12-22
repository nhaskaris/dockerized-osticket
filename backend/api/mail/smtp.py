import hashlib
import logging
import re
import smtplib
import ssl
from contextlib import contextmanager
from dataclasses import dataclass
from email.message import EmailMessage

from django.conf import settings
from django.utils import timezone

from osticket.models import Config, EmailAccount

from .secrets import SecretMissing, decrypt, encrypt

log = logging.getLogger("api.mail")
TIMEOUT = 30


class Unsupported(Exception):
    pass


@dataclass
class Account:
    id: int
    host: str
    port: int
    security: str | None
    username: str | None
    password: str | None
    allow_spoofing: bool
    address: str


def connection(host: str, port: int) -> tuple[str, str | None]:
    """AccountSetting: a "ssl://" or "tls://" prefix wins, otherwise the standard ports decide."""
    security = None
    if found := re.match(r"^(ssl|tls|plain)://(.+)$", host, re.IGNORECASE):
        scheme, host = found.group(1).lower(), found.group(2)
        security = None if scheme == "plain" else scheme
    elif port in (465, 993, 995):
        security = "ssl"
    elif port == 587:
        security = "tls"
    return host, security


def namespace_of(account: EmailAccount) -> str:
    return f"email.{account.email_id}.account.{account.pk}"


def _subkey(username: str, namespace: str) -> str:
    # osTicket passes md5(username . namespace) as the sub key, and the key derivation hashes it once more
    return hashlib.md5((username + namespace).encode(), usedforsecurity=False).hexdigest()


def stored_username(account: EmailAccount) -> str | None:
    return Config.objects.filter(namespace=namespace_of(account), key="username").values_list("value", flat=True).first()


def store_credentials(account: EmailAccount, username: str, password: str) -> None:
    namespace = namespace_of(account)
    for key, value in (("username", username), ("passwd", encrypt(password, _subkey(username, namespace)))):
        Config.objects.update_or_create(namespace=namespace, key=key, defaults={"value": value, "updated": timezone.now()})


def basic_credentials(holder: EmailAccount) -> tuple[str, str]:
    namespace = namespace_of(holder)
    values = dict(Config.objects.filter(namespace=namespace, key__in=["username", "passwd"]).values_list("key", "value"))
    if "username" not in values or "passwd" not in values:
        raise SecretMissing(f"no credentials stored for {namespace}")
    password = decrypt(values["passwd"], _subkey(values["username"], namespace))
    if password is None:
        raise SecretMissing(f"the password of {namespace} cannot be decrypted (is SECRET_SALT the site's?)")
    return values["username"], password


def load(account: EmailAccount) -> Account:
    kind = (account.auth_bk or "").split(":")[0]
    holder = account
    if kind == "mailbox":
        holder = EmailAccount.objects.filter(email_id=account.email_id, type="mailbox").first() or account
        kind = (holder.auth_bk or "").split(":")[0]
    username = password = None
    if kind == "basic":
        username, password = basic_credentials(holder)
    elif kind != "none":
        raise Unsupported(f"sign-in method {account.auth_bk!r} is not supported yet")
    host, security = connection(account.host, int(account.port or 0))
    return Account(account.pk, host, int(account.port or 25), security, username, password,
                   bool(account.allow_spoofing), account.email.email if account.email else "")


def accounts_for(email_id: int | None) -> list[EmailAccount]:
    found: dict[int, EmailAccount] = {}
    wanted = EmailAccount.objects.filter(type="smtp", active=1).select_related("email")
    if email_id and (own := wanted.filter(email_id=email_id).first()):
        found[own.pk] = own
    default_id = int(Config.objects.filter(namespace="core", key="default_smtp_id").values_list("value", flat=True).first() or 0)
    if default_id and (default := wanted.filter(pk=default_id).first()):
        found.setdefault(default.pk, default)
    return list(found.values())


@contextmanager
def session(account: Account):
    """A connection to the server, encrypted and signed in as the account says."""
    context = ssl.create_default_context()
    if not settings.OST_SMTP_VERIFY_CERT:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    if account.security == "ssl":
        client = smtplib.SMTP_SSL(account.host, account.port, timeout=TIMEOUT, context=context)
    else:
        client = smtplib.SMTP(account.host, account.port, timeout=TIMEOUT)
    with client:
        client.ehlo()
        if account.security == "tls":
            client.starttls(context=context)
            client.ehlo()
        if account.username:
            client.login(account.username, account.password or "")
        yield client


def deliver(account: Account, message: EmailMessage, recipients: list[str], envelope_from: str) -> None:
    with session(account) as client:
        client.send_message(message, from_addr=envelope_from, to_addrs=recipients)


def send(email_id: int | None, message: EmailMessage, recipients: list[str], envelope_from: str) -> bool:
    """Try each account in turn; True when one accepted the message. Failures are logged, never raised."""
    for row in accounts_for(email_id):
        try:
            account = load(row)
            if not account.allow_spoofing and account.address and account.address.lower() != _address(message["From"]):
                message["Sender"] = account.address
            deliver(account, message, recipients, envelope_from)
            return True
        except (Unsupported, SecretMissing, OSError, smtplib.SMTPException) as exc:
            log.error("Unable to email via SMTP %s: %s", row.host, exc)
    log.error("No SMTP account could send the message %s", message["Message-ID"])
    return False


def _address(header) -> str:
    found = re.search(r"<([^>]+)>", str(header))
    return (found.group(1) if found else str(header)).lower()
