"""The profile of a registered end user, and changing the address it signs in with (include/class.emailchange.php)."""

import hashlib
import hmac
import json
import secrets
import time
import zoneinfo
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response

from osticket.models import Config, FormEntry, FormEntryValue, User, UserAccount, UserEmail

from . import content_i18n, directory, kb_files, portal_fields
from .admin_common import validated
from .create import USER_FORM_ID
from .directory import invalid
from .mail import smtp, system
from .mail.alerts import alert_sender
from .mail.messageid import message_id
from .passwords import hash_new, verify
from .portal import FORBID_RESET, REQUIRE_RESET, PortalView, Visitor, require_visitor, sign_in
from .portal_account import Limit, zones
from .portal_fields import CLIENT_EDIT
from .problems import Problem
from .users import _copy, clean_email, clean_name, display_name, email_of

CHANGES = "client-email-change"
WINDOW = 3600


def _registered(request) -> Visitor:
    who = require_visitor(request)
    if who.guest:
        raise Problem(403, "forbidden", "Access denied")
    return who


def _entries(user: User):
    return FormEntry.objects.filter(object_type="U", object_id=user.pk, form__type="U").select_related("form").order_by("sort", "pk")


def _own_password(account: UserAccount) -> bool:
    return bool(account.passwd) and account.backend in (None, "", "client")


def _may_change_email(who: Visitor) -> bool:
    field = next((f for f in directory.form_fields(USER_FORM_ID) if f.name == "email"), None)
    return _own_password(who.account) and bool(field and (field.flags or 0) & CLIENT_EDIT)


def _pending(user: User) -> str:
    row = Config.objects.filter(namespace=CHANGES, key=f"user:{user.pk}").first()
    try:
        data = json.loads(row.value) if row else {}
    except ValueError:
        return ""
    if data.get("expires", 0) < time.time() or str(data.get("old", "")).lower() != email_of(user).lower():
        return ""
    return data.get("new", "")


def profile(who: Visitor) -> dict:
    user, account = who.user, who.account
    groups = []
    for entry in _entries(user):
        values = {v.field_id: v for v in FormEntryValue.objects.filter(entry=entry)}
        listed = []
        for field in portal_fields.shown(entry.form_id):
            info = portal_fields.info(field, values.get(field.pk))
            if field.name in portal_fields.OWN:
                info["value"] = info["display"] = user.name if field.name == "name" else email_of(user)
            if field.name == "email":
                info["editable"] = False
            listed.append(info)
        if listed:
            groups.append({"title": content_i18n.form_title(entry.form), "fields": listed})
    return {
        "name": display_name(user), "email": email_of(user), "groups": groups, "zones": zones(),
        "timezone": account.timezone or "", "lang": account.lang or "", "languages": kb_files.languages(),
        "can_change_password": not account.status & FORBID_RESET and account.backend in (None, "", "client"),
        "must_change_password": who.must_change_password, "can_change_email": _may_change_email(who),
        "pending_email": _pending(user),
    }


class ProfileInput(serializers.Serializer):
    name = serializers.CharField(max_length=128, required=False)
    fields = serializers.DictField(required=False)
    timezone = serializers.CharField(max_length=64, required=False, allow_blank=True)
    lang = serializers.CharField(max_length=16, required=False, allow_blank=True)
    current_password = serializers.CharField(max_length=128, required=False, trim_whitespace=False, default="")
    new_password = serializers.CharField(max_length=128, required=False, trim_whitespace=False)


class Me(PortalView):
    def get(self, request):
        return Response(profile(_registered(request)))

    def patch(self, request):
        who = _registered(request)
        data = validated(ProfileInput, request)
        user, account = who.user, who.account
        if who.must_change_password and not data.get("new_password"):
            raise Problem(403, "password-change-required", "You must change your password first.")
        if data.get("timezone") and data["timezone"] not in zoneinfo.available_timezones():
            raise invalid("timezone", "Unknown time zone")
        offered = kb_files.languages()
        if data.get("lang") and data["lang"] not in (offered["primary"], *offered["others"]):
            raise invalid("lang", "Unknown language")
        new_hash = self._password(request, who, data["current_password"], data["new_password"]) if data.get("new_password") else None
        with transaction.atomic():
            if "name" in data or "fields" in data:
                self._contact(user, data)
            for column in ("timezone", "lang"):
                if column in data:
                    setattr(account, column, data[column] or None)
            if new_hash:
                account.passwd = new_hash
                account.status &= ~REQUIRE_RESET
                Config.objects.filter(namespace="pwreset", value=f"c{user.pk}").delete()
            account.save()
        if new_hash:
            sign_in(request, user, account)
        return Response(profile(Visitor(user, account, None)))

    def _password(self, request, who: Visitor, current: str, new: str) -> str:
        account, user = who.account, who.user
        if account.status & FORBID_RESET or account.backend not in (None, "", "client"):
            raise invalid("new_password", "Password change is not enabled for your account")
        limit = Limit(request, f"password:{user.pk}")
        limit.check()
        if not verify(current, account.passwd).ok:
            limit.strike()
            raise invalid("current_password", "Current password is incorrect")
        identity = type("Who", (), {"username": account.username or "", "first_name": user.name, "last_name": "",
                                    "email": email_of(user)})
        try:
            validate_password(new, user=identity())
        except DjangoValidationError as exc:
            raise invalid("new_password", " ".join(exc.messages)) from None
        return hash_new(new)

    def _contact(self, user: User, data: dict) -> None:
        changed = False
        if "name" in data:
            name = clean_name(data["name"])
            changed = name != user.name
            user.name = name
        stored = portal_fields.read(USER_FORM_ID, data.get("fields") or {}, partial=True)
        if directory.save_values("U", user.pk, USER_FORM_ID, stored) or changed:
            user.updated = timezone.now()
            user.save()
            _copy(user, stored)


# ---- a new address: asked for while signed in, completed from the link mailed to it ------------------------------

class EmailInput(serializers.Serializer):
    email = serializers.CharField(max_length=255, required=False)
    password = serializers.CharField(max_length=128, required=False, trim_whitespace=False)
    user = serializers.IntegerField(required=False, min_value=1)
    token = serializers.CharField(max_length=128, required=False)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _plain_mail(address: str, subject: str, body: str) -> bool:
    sender = alert_sender()
    if not settings.OST_MAIL_ENABLED or sender is None:
        return False
    message = EmailMessage()
    message["From"] = formataddr((sender.name, sender.email))
    message["To"] = address
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = f"<{message_id(sender.email, utype='U', user_id=0, entry_id=0, thread_id=0)}>"
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(body)
    return smtp.send(sender.pk, message, [address], sender.email)


class Email(PortalView):
    """PUT {email, password}: ask for the change. PUT {user, token}: the link was followed."""

    def put(self, request):
        data = validated(EmailInput, request)
        if data.get("token") and data.get("user"):
            return self._confirm(request, data["user"], data["token"])
        return self._ask(request, data.get("email", ""), data.get("password", ""))

    def _ask(self, request, address: str, password: str):
        who = _registered(request)
        if not _may_change_email(who):
            raise Problem(403, "forbidden", "Email changes are unavailable for this account.")
        address = clean_email(address)
        user = who.user
        if address.lower() == email_of(user).lower() or UserEmail.objects.filter(address__iexact=address).exists():
            raise invalid("email", "Enter a different, unused email address.")
        limit = Limit(request, f"email:{user.pk}")
        limit.check()
        limit.strike()
        if not verify(password, who.account.passwd).ok:
            raise invalid("password", "Current password is required.")
        token = secrets.token_urlsafe(36)
        Config.objects.update_or_create(namespace=CHANGES, key=f"user:{user.pk}", defaults={
            "value": json.dumps({"old": email_of(user), "new": address, "token_hash": _digest(token),
                                 "expires": int(time.time()) + WINDOW}), "updated": timezone.now()})
        link = f"{system.base_url()}/email-change.php?{urlencode({'user': user.pk, 'token': token})}"
        if not _plain_mail(address, "Confirm your new email address",
                           f"Confirm this address for your help desk account: {link}"):
            Config.objects.filter(namespace=CHANGES, key=f"user:{user.pk}").delete()
            raise Problem(503, "unavailable", "Unable to send a confirmation email.")
        _plain_mail(email_of(user), "Email change requested",
                    "An email change was requested for your help desk account. Your current address remains active until "
                    "the new address is confirmed.")
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _confirm(self, request, user_id: int, token: str):
        bad = Problem(400, "invalid-token", "This email confirmation link is invalid or expired.")
        limit = Limit(request, "email-confirm")
        limit.check()
        row = Config.objects.filter(namespace=CHANGES, key=f"user:{user_id}").first()
        try:
            pending = json.loads(row.value) if row else {}
        except ValueError:
            pending = {}
        if not (hmac.compare_digest(str(pending.get("token_hash", "")), _digest(token))
                and pending.get("expires", 0) >= time.time()):
            limit.strike()
            raise bad
        user = User.objects.filter(pk=user_id).select_related("default_email").first()
        account = UserAccount.objects.filter(user=user).first() if user else None
        old, new = email_of(user) if user else "", pending.get("new", "")
        if (account is None or not account.status & 0x1 or account.status & 0x2 or not _own_password(account)
                or old.lower() != str(pending.get("old", "")).lower() or UserEmail.objects.filter(address__iexact=new).exists()):
            raise Problem(409, "conflict", "This email change can no longer be completed.")
        with transaction.atomic():
            if not Config.objects.filter(pk=row.pk).delete()[0]:  # a second use must not complete the change again
                raise bad
            UserEmail.objects.filter(pk=user.default_email_id).update(address=new)
            Config.objects.filter(namespace="pwreset", value=f"c{user.pk}").delete()
        user = User.objects.select_related("default_email").get(pk=user.pk)
        _copy(user, {})
        _plain_mail(old, "Email address changed", "The email address for your help desk account was changed.")
        return Response(status=status.HTTP_204_NO_CONTENT)
