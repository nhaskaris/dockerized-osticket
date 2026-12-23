"""Signing in to the portal, registering and resetting a password (include/client/api/account.php)."""

import logging
import secrets
import string
import struct
import time
import zoneinfo
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response

from osticket.models import (
    Config,
    Content,
    ThreadCollaborator,
    Ticket,
    TicketCdata,
    User,
    UserAccount,
    UserEmail,
)

from . import directory, plugins, portal_fields, portal_sso, richtext, throttle
from .admin_common import validated
from .clientip import client_ip
from .create import USER_FORM_ID, org_for_domain
from .directory import invalid
from .i18n.current import tr
from .mail import system
from .mail.messageid import BASE32, access_token
from .mail.notices import company
from .mail.render import NameValue, render
from .passwords import hash_new, verify
from .portal import (
    CONFIRMED,
    FORBID_RESET,
    LOCKED,
    REQUIRE_RESET,
    PortalView,
    core,
    on_ticket,
    sign_in,
    sign_out,
    switched_on,
    visitor,
)
from .portal_public import user_info
from .problems import Problem
from .users import _copy, clean_email, clean_name, display_name, email_of

log = logging.getLogger("api.portal")

TOKEN_DAYS = 7
BANNER = ("Sign In", "To better serve you, we encourage our clients to register for an account.")


def _bad_sign_in():
    return Problem(401, "invalid-credentials", "Invalid username or password - Please try again!")


class Limit:
    """Failed attempts per account and address, with the limits for end users from the admin panel."""

    def __init__(self, request, who: str):
        self.who, self.ip = who, client_ip(request)
        maximum, window = core("client_max_logins", "4"), core("client_login_timeout", "2")
        self.maximum = max(int(maximum), 1) if maximum.isdigit() else 4
        self.window = min(max(int(window) * 60, 60), 3600) if window.isdigit() else 120

    def _counts(self, strike: bool) -> dict:
        try:
            return throttle.counts(self.who, self.ip, self.window, strike=strike, realm="user")
        except throttle.ThrottleUnavailable:
            raise Problem(503, "unavailable", "Sign-in is not available right now") from None

    def check(self) -> None:
        if throttle.over_limit(self._counts(False), self.maximum):
            raise Problem(429, "too-many-attempts", "You've reached maximum failed login attempts allowed.")

    def strike(self) -> None:
        self._counts(True)

    def failed(self) -> None:
        throttle.report(self._counts(True), self.maximum, self.who, self.ip, realm="user")

    def clear(self) -> None:
        throttle.clear_account(self.who, self.ip, self.window, realm="user")


def find_account(username: str) -> UserAccount | None:
    accounts = UserAccount.objects.select_related("user", "user__default_email")
    if "@" in username:
        return accounts.filter(user__emails__address__iexact=username).first()
    return accounts.filter(username__iexact=username).first() if username else None


def _allowed(account: UserAccount) -> None:
    if not account.status & CONFIRMED:
        raise Problem(403, "unconfirmed", "Account confirmation required")
    if account.status & LOCKED:
        raise Problem(403, "locked", "Account is administratively locked")


def _ticket_token(token: str) -> tuple[User, Ticket]:
    """TicketUser::lookupByToken(): the signed link of the "access link" and ticket mails."""
    invalid_link = Problem(401, "invalid-token", "This link is no longer valid.")
    if not switched_on("allow_auth_tokens") or len(token) != 88 or token[:3] not in ("o2x", "c2x"):
        raise invalid_link
    owner, ids, issued = token[0] == "o", token[3:16], token[16:24]
    try:
        bits = "".join(f"{BASE32.index(c):05b}" for c in ids)
        person_id, ticket_id = struct.unpack("<II", int(bits[:64], 2).to_bytes(8, "big"))
        issued_at = int(issued, 16)
    except (ValueError, struct.error):
        raise invalid_link from None
    ticket = Ticket.objects.filter(pk=ticket_id).first()
    if ticket is None or not 0 <= time.time() - issued_at <= TOKEN_DAYS * 86400:
        raise invalid_link
    created = ticket.created.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    expected = access_token(owner=owner, user_id=person_id, ticket_id=ticket_id, ticket_created=created, issued_at=issued_at)
    if not secrets.compare_digest(expected, token):
        raise invalid_link
    if owner:
        user_id = person_id if ticket.user_id == person_id else None
    else:
        user_id = ThreadCollaborator.objects.filter(pk=person_id, thread__object_type="T",
                                                    thread__object_id=ticket_id).values_list("user_id", flat=True).first()
    user = User.objects.filter(pk=user_id).select_related("default_email").first() if user_id else None
    if user is None:
        raise invalid_link
    return user, ticket


def send_ticket_link(user: User, ticket: Ticket) -> bool:
    """Ticket::sendAccessLink()."""
    base = system.base_url()
    if switched_on("allow_auth_tokens"):
        collaborator = None
        if ticket.user_id != user.pk:
            collaborator = ThreadCollaborator.objects.filter(thread__object_type="T", thread__object_id=ticket.pk, user=user).first()
        token = access_token(owner=collaborator is None, user_id=(collaborator or user).pk, ticket_id=ticket.pk,
                             ticket_created=ticket.created.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"))
        link = f"{base}/view.php?auth={token}"
    else:
        link = f"{base}/view.php?id={ticket.pk}"
    cdata = TicketCdata.objects.filter(ticket_id=ticket.pk).first()
    name, address = display_name(user), email_of(user)
    recipient = SimpleNamespace(pk=user.pk, name=name, email=address)
    return system.send_to_user(recipient, "access-link", {
        "recipient": {"name": NameValue(name), "ticket_link": link},
        "ticket": {"id": ticket.pk, "number": ticket.number or "", "subject": (cdata.subject if cdata else "") or ""},
    })


class SignInInput(serializers.Serializer):
    username = serializers.CharField(max_length=255, required=False)
    password = serializers.CharField(max_length=128, required=False, trim_whitespace=False)
    email = serializers.CharField(max_length=255, required=False)
    number = serializers.CharField(max_length=32, required=False)
    token = serializers.CharField(max_length=128, required=False)


class SignInPage(PortalView):
    def get(self, request):
        page = Content.objects.filter(type="banner-client", isactive=1).first()
        title, body = (page.name, page.body) if page else BANNER
        mode = core("client_registration", "public")
        scope = {"company": company()}
        title, body = render(title, scope, is_html=False), render(body, scope, is_html=True)
        return Response({"title": title, "html": richtext.clean(body), "registration": mode,
                         "lookup_only": mode == "disabled", "allow_reset": switched_on("allow_pw_reset", "1"),
                         "external": portal_sso.listed()})


class Sessions(PortalView):
    """POST: an account, a guest's ticket number with its address, or the token of a mailed link. DELETE: sign out."""

    def post(self, request):
        data = validated(SignInInput, request)
        if data.get("token"):
            user, ticket = _ticket_token(data["token"])
            sign_in(request, user, None, ticket.pk)
            return self._signed_in(request, ticket.pk)
        if "username" in data:
            return self._account(request, data["username"].strip(), data.get("password", ""))
        if data.get("email") and data.get("number"):
            return self._ticket(request, data["email"].strip(), data["number"].strip())
        raise invalid("username", "Valid username or email address is required")

    def delete(self, request):
        sign_out(request)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _signed_in(self, request, ticket_id=None):
        return Response({"status": "ok", "user": user_info(visitor(request)), "ticket_id": ticket_id})

    def _account(self, request, username: str, password: str):
        limit = Limit(request, username)
        limit.check()
        plugins.sign_in_check(request, "user", username)
        account = find_account(username)
        verdict = verify(password, account.passwd if account else None)
        if account is None or not verdict.ok:
            limit.failed()
            raise _bad_sign_in()
        _allowed(account)
        if verdict.new_hash:
            UserAccount.objects.filter(pk=account.pk).update(passwd=verdict.new_hash)
            account.passwd = verdict.new_hash
        limit.clear()
        sign_in(request, account.user, account)
        return self._signed_in(request)

    def _ticket(self, request, email: str, number: str):
        limit = Limit(request, email)
        limit.check()
        plugins.sign_in_check(request, "user", email)
        ticket = Ticket.objects.filter(number=number).first()
        address = UserEmail.objects.filter(address__iexact=email).select_related("user", "user__default_email").first()
        if ticket is None or address is None or address.user is None or not on_ticket(address.user, ticket):
            limit.failed()
            raise Problem(401, "invalid-credentials", "Invalid email or ticket number - Please try again!")
        if switched_on("client_verify_email", "1"):
            limit.strike()  # also bounds how many mails can be requested
            send_ticket_link(address.user, ticket)
            return Response({"status": "link", "message": tr("Access link sent to your email!")})
        sign_in(request, address.user, None, ticket.pk)
        return self._signed_in(request, ticket.pk)


# ---- registration --------------------------------------------------------------------------------------------

class RegisterInput(serializers.Serializer):
    name = serializers.CharField(max_length=128)
    email = serializers.CharField(max_length=255)
    fields = serializers.DictField(required=False, default=dict)
    timezone = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")


def _registration_open() -> None:
    if core("client_registration", "public") not in ("public", "auto"):
        raise Problem(404, "not-found", "Page Not Found")


def zones() -> list[str]:
    return sorted(zoneinfo.available_timezones())


class Accounts(PortalView):
    """GET: the empty registration form. POST: register; the account starts working through the mailed link."""

    def get(self, request):
        _registration_open()
        return Response({"fields": [portal_fields.info(f) for f in portal_fields.shown(USER_FORM_ID)], "zones": zones()})

    def post(self, request):
        _registration_open()
        data = validated(RegisterInput, request)
        limit = Limit(request, "register")
        limit.check()
        limit.strike()
        plugins.sign_in_check(request, "register", data["email"])
        email, name = clean_email(data["email"]), clean_name(data["name"])
        if data["timezone"] and data["timezone"] not in zoneinfo.available_timezones():
            raise invalid("timezone", "Unknown time zone")
        if find_account(email):
            raise invalid("email", "Email already registered. Would you like to sign in?")
        stored = portal_fields.read(USER_FORM_ID, data["fields"], partial=False)
        with transaction.atomic():
            now = timezone.now()
            # somebody else's record is not rewritten by a registration
            address = UserEmail.objects.filter(address__iexact=email).select_related("user").first()
            user = address.user if address else None
            if user is None:
                user = User.objects.create(org=org_for_domain(email), default_email=None, status=0, name=name,
                                           created=now, updated=now)
                user.default_email = UserEmail.objects.create(user=user, flags=0, address=email)
                user.save()
                directory.add_entry(USER_FORM_ID, "U", user.pk, stored)
                _copy(user, stored)
            UserAccount.objects.create(user=user, status=0, registered=now, timezone=data["timezone"] or None)
            if not _send_token(user, "registration-client"):
                raise Problem(503, "unavailable", "Unable to send the email. Please try again!")
        page = Content.objects.filter(type="registration-confirm", isactive=1).first()
        return Response({"title": page.name if page else "Account registration",
                         "html": richtext.clean(page.body) if page else ""}, status=status.HTTP_201_CREATED)


# ---- password reset and activation ---------------------------------------------------------------------------

def _send_token(user: User, template: str) -> bool:
    """A one-time link to pwreset.php, remembered in the `pwreset` config."""
    token = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(48))
    Config.objects.create(namespace="pwreset", key=token, value=f"c{user.pk}", updated=timezone.now())
    link = f"{system.base_url()}/pwreset.php?token={token}"
    recipient = SimpleNamespace(pk=user.pk, name=display_name(user), email=email_of(user))
    if system.send_to_user(recipient, template, {"token": token, "reset_link": link, "link": link}):
        return True
    Config.objects.filter(namespace="pwreset", key=token).delete()
    return False


class ResetRequestInput(serializers.Serializer):
    username = serializers.CharField(max_length=255)


class PasswordResets(PortalView):
    """POST: mail a reset link. The answer is the same, after about the same time, whether or not there is an account."""

    def post(self, request):
        if not switched_on("allow_pw_reset", "1"):
            raise Problem(403, "forbidden", "Password resets are disabled")
        username = validated(ResetRequestInput, request)["username"].strip()
        plugins.sign_in_check(request, "reset", username)
        limit = Limit(request, f"reset:{username}")
        limit.check()
        limit.strike()
        started = time.monotonic()
        account = find_account(username)
        if (account and account.passwd and account.backend in (None, "", "client")
                and not account.status & (FORBID_RESET | LOCKED)):
            _send_token(account.user, "pwreset-client")
        time.sleep(max(0, 1.4 + secrets.randbelow(250) / 1000 - (time.monotonic() - started)))
        return Response(status=status.HTTP_204_NO_CONTENT)


def _token_account(token: str) -> UserAccount:
    gone = Problem(404, "invalid-token", "This link is no longer valid.")
    row = Config.objects.filter(namespace="pwreset", key=token[:64]).first()
    window = core("pw_reset_window", "30")
    if (row is None or not row.value.startswith("c") or not window.isdigit()
            or row.updated < datetime.now(UTC) - timedelta(minutes=int(window))):
        raise gone
    account = (UserAccount.objects.filter(user_id=row.value[1:]).select_related("user", "user__default_email").first())
    if account is None or account.backend not in (None, "", "client"):
        raise gone
    return account


class ResetInput(serializers.Serializer):
    username = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    new_password = serializers.CharField(max_length=128, required=False, trim_whitespace=False, default="")


class PasswordReset(PortalView):
    """The link of a registration or reset mail. GET: is it good, and what it needs. PUT: use it and sign in."""

    def get(self, request, token: str):
        account = _token_account(token)
        activation = not account.status & CONFIRMED
        return Response({"activation": activation, "needs_password": not (activation and account.passwd)})

    def put(self, request, token: str):
        data = validated(ResetInput, request)
        limit = Limit(request, "reset-token")
        limit.check()
        try:
            account = _token_account(token)
        except Problem:
            limit.strike()
            raise
        activation = not account.status & CONFIRMED
        if account.status & LOCKED:
            raise Problem(403, "locked", "Account is administratively locked")
        new = "" if activation and account.passwd else data["new_password"]
        if not (activation and account.passwd):
            if not activation:
                if not switched_on("allow_pw_reset", "1") or account.status & FORBID_RESET:
                    raise Problem(403, "forbidden", "Password resets are disabled")
                given = find_account(data["username"].strip())
                if given is None or given.pk != account.pk:
                    limit.strike()
                    raise invalid("username", "Invalid user-id given")
            if not new:
                raise invalid("new_password", "New password is required")
            user = account.user
            who = SimpleNamespace(username=account.username or "", first_name=user.name, last_name="", email=email_of(user))
            try:
                validate_password(new, user=who)
            except DjangoValidationError as exc:
                raise invalid("new_password", " ".join(exc.messages)) from None
            account.passwd = hash_new(new)
            account.status &= ~REQUIRE_RESET
        account.status |= CONFIRMED
        try:
            with transaction.atomic():
                # a link works once, also when two requests arrive together
                if not Config.objects.filter(namespace="pwreset", key=token[:64]).delete()[0]:
                    raise Problem(404, "invalid-token", "This link is no longer valid.")
                UserAccount.objects.filter(pk=account.pk).update(passwd=account.passwd, status=account.status)
                Config.objects.filter(namespace="pwreset", value=f"c{account.user_id}").delete()
        except DatabaseError:
            log.exception("could not store the password of user %s", account.user_id)
            raise Problem(503, "unavailable", "Resetting the password is not available right now") from None
        sign_in(request, account.user, account)
        return Response({"status": "ok", "activated": activation})
