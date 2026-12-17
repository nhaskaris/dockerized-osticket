"""MailFetcher::run(): poll the active mailboxes and hand every message to the intake."""

import logging
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from django.db.models import F, Q
from django.utils import timezone

from osticket.models import EmailAccount

from . import alerts, intake, mailbox, smtp
from .notices import config
from .parse import ParseError

log = logging.getLogger("api.fetch")
MAX_ERRORS = 5
RETRY_AFTER = timedelta(minutes=10)
DEFAULT_MAX = 30
TIME_BUDGET = 240


def polling_enabled() -> bool:
    return config("enable_mail_polling", "0") not in ("0", "")


def due_accounts():
    now = timezone.now()
    ready = Q(num_errors__lte=MAX_ERRORS) | Q(last_error__lte=now - RETRY_AFTER)
    rows = EmailAccount.objects.filter(type="mailbox", active=1).filter(ready).select_related("email").order_by("last_activity", "pk")
    return [a for a in rows if a.last_activity is None or a.last_activity + timedelta(minutes=a.fetchfreq or 0) <= now]


def run(*, force: bool = False) -> dict:
    stats = {"accounts": 0, "messages": 0, "errors": 0}
    if not (force or polling_enabled()):
        return stats
    started = timezone.now()
    for account in due_accounts() if not force else EmailAccount.objects.filter(type="mailbox", active=1).select_related("email"):
        if (timezone.now() - started).total_seconds() > TIME_BUDGET:
            break
        stats["accounts"] += 1
        try:
            stats["messages"] += fetch_account(account)
        except Exception as exc:  # noqa: BLE001 - one broken mailbox must not stop the others
            stats["errors"] += 1
            _failed(account, exc)
    return stats


def _failed(account: EmailAccount, exc: Exception) -> None:
    log.warning("Mailbox %s: %s", account.email.email if account.email else account.pk, exc)
    EmailAccount.objects.filter(pk=account.pk).update(
        num_errors=F("num_errors") + 1, last_error=timezone.now(), last_error_msg=str(exc)[:1000])
    if account.num_errors + 1 >= MAX_ERRORS:
        _alert_admin(account, exc)


def _alert_admin(account: EmailAccount, exc: Exception) -> None:
    admin = config("admin_email")
    sender = alerts.alert_sender()
    if not admin or sender is None:
        return
    name = account.email.email if account.email else str(account.pk)
    body = (f"osTicket is having trouble fetching emails from the following mail account:\n\nEmail: {name}\n"
            f"Host Info: {account.host}:{account.port}\nError: {exc}\n\n{account.num_errors + 1} consecutive errors. "
            f"Maximum of {MAX_ERRORS} allowed\n\nNext delayed login attempt in aprox. {RETRY_AFTER.seconds // 60} minutes\n\n"
            f"{config('helpdesk_url')}")
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = admin
    message["Subject"] = "Mail Fetch Failure Alert"
    message["Date"] = formatdate(localtime=False)
    message.set_content(body)
    try:
        smtp.send(sender.pk, message, [admin], sender.email)
    except Exception:  # noqa: BLE001 - the alert must not hide the original error
        log.exception("The mail fetch failure alert was not sent")


def fetch_account(account: EmailAccount) -> int:
    box = mailbox.open_mailbox(account)
    try:
        done = process_mailbox(box, account)
    finally:
        box.close()
    EmailAccount.objects.filter(pk=account.pk).update(last_activity=timezone.now(), num_errors=0, last_error=None, last_error_msg=None)
    return done


def process_mailbox(box: mailbox.Mailbox, account: EmailAccount) -> int:
    limit = int(account.fetchmax or 0) or DEFAULT_MAX
    total = box.count()
    if not total:
        return 0
    numbers = range(total - limit + 1, total + 1) if total > limit else range(1, total + 1)
    archive = account.archivefolder if (account.protocol or "").upper() == "IMAP" and (account.postfetch or "").lower() == "archive" else None
    delete = (account.postfetch or "").lower() == "delete"
    done = errors = 0
    for number in numbers:
        try:
            result = intake.process(box.raw(number), account.email_id)
        except intake.Denied as exc:
            log.warning("Ticket denied: %s", exc)
            result = True
        except ParseError as exc:
            log.warning("Unreadable message %s in %s: %s", number, account.email_id, exc)
            result = None
        except Exception:  # noqa: BLE001 - count it and carry on with the next message
            log.exception("Message %s of mailbox %s failed", number, account.email_id)
            result = None
        if result:
            box.seen(number)
            if archive:
                box.move(number, archive)
            elif delete:
                box.remove(number)
            done += 1
            errors = 0
        else:
            errors += 1
    box.expunge()
    if errors > done:
        log.warning("Excessive errors processing emails for %s:%s (%s) [%d/%d - %d/%d]",
                    account.host, account.port, account.email_id, total, limit, done, errors)
    return done

