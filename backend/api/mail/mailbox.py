import imaplib
import poplib
import ssl

from django.conf import settings

from osticket.models import EmailAccount

from . import smtp

TIMEOUT = 30


class Mailbox:
    def count(self) -> int: ...
    def raw(self, number: int) -> bytes: ...
    def seen(self, number: int) -> None: ...
    def move(self, number: int, folder: str) -> None: ...
    def remove(self, number: int) -> None: ...
    def expunge(self) -> None: ...
    def close(self) -> None: ...


def _context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if not settings.OST_SMTP_VERIFY_CERT:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


class Imap(Mailbox):
    def __init__(self, host: str, port: int, security: str | None, user: str, password: str, folder: str):
        if security == "ssl":
            self.client = imaplib.IMAP4_SSL(host, port, ssl_context=_context(), timeout=TIMEOUT)
        else:
            self.client = imaplib.IMAP4(host, port, timeout=TIMEOUT)
            if security == "tls":
                self.client.starttls(ssl_context=_context())
        self.client.login(user, password)
        status, data = self.client.select(f'"{folder or "INBOX"}"')
        if status != "OK":
            raise OSError(f"Cannot open the folder {folder or 'INBOX'}")
        self.total = int(data[0])

    def ensure_folder(self, folder: str) -> bool:
        if self.client.status(f'"{folder}"', "(MESSAGES)")[0] == "OK":
            return True
        return self.client.create(f'"{folder}"')[0] == "OK"

    def count(self) -> int:
        return self.total

    def raw(self, number: int) -> bytes:
        status, data = self.client.fetch(str(number), "(BODY.PEEK[])")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            raise OSError(f"Cannot read message {number}")
        return data[0][1]

    def seen(self, number: int) -> None:
        self.client.store(str(number), "+FLAGS", "\\Seen")

    def move(self, number: int, folder: str) -> None:
        status, _ = self.client.copy(str(number), f'"{folder}"')
        if status == "OK":
            self.remove(number)

    def remove(self, number: int) -> None:
        self.client.store(str(number), "+FLAGS", "\\Deleted")

    def expunge(self) -> None:
        self.client.expunge()

    def close(self) -> None:
        try:
            self.client.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


class Pop(Mailbox):
    def __init__(self, host: str, port: int, security: str | None, user: str, password: str):
        if security == "ssl":
            self.client = poplib.POP3_SSL(host, port, timeout=TIMEOUT, context=_context())
        else:
            self.client = poplib.POP3(host, port, timeout=TIMEOUT)
            if security == "tls":
                self.client.stls(context=_context())
        self.client.user(user)
        self.client.pass_(password)
        self.total = len(self.client.list()[1])

    def count(self) -> int:
        return self.total

    def raw(self, number: int) -> bytes:
        return b"\r\n".join(self.client.retr(number)[1])

    def seen(self, number: int) -> None:
        pass

    def move(self, number: int, folder: str) -> None:
        pass

    def remove(self, number: int) -> None:
        self.client.dele(number)

    def expunge(self) -> None:
        pass

    def close(self) -> None:
        try:
            self.client.quit()
        except (poplib.error_proto, OSError):
            pass


def open_mailbox(account: EmailAccount, loaded=None) -> Mailbox:
    """`loaded` signs in with details that are not saved yet."""
    loaded = loaded or smtp.load(account)
    if not loaded.username:
        raise smtp.Unsupported("a mailbox needs a user name and password")
    host, security = smtp.connection(account.host, int(account.port or 0))
    if (account.encryption or "").upper() in ("SSL", "TLS") and security is None:
        security = "ssl" if account.encryption.upper() == "SSL" else "tls"
    if (account.protocol or "").upper() == "POP":
        return Pop(host, int(account.port or 110), security, loaded.username, loaded.password or "")
    return Imap(host, int(account.port or 143), security, loaded.username, loaded.password or "", account.folder or "")
