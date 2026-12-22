"""System e-mail addresses with their mailbox and SMTP settings (class.email.php). Passwords and OAuth tokens are set on
the authentication routes, not here: this screen keeps the authentication an account already has."""

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers

from osticket.models import Config, Department, Email, EmailAccount, HelpTopic, Staff, TicketPriority

from .admin_common import clean_name
from .admin_manage import RESOURCES, Resource, choices, core
from .directory import invalid
from .problems import Problem

POSTFETCH = {"archive": "Archive - Move to folder", "delete": "Delete emails", "nothing": "Do Nothing (not recommended)"}
PROTOCOLS = {"IMAP": "IMAP", "POP": "POP"}
SMTP_ONLY_AUTH = {"mailbox": "Same as Remote Mailbox", "none": "None - No Authentication Required"}


class MailboxInput(serializers.Serializer):
    active = serializers.BooleanField(required=False)
    host = serializers.CharField(required=False, allow_blank=True, max_length=128)
    port = serializers.IntegerField(required=False, min_value=0, max_value=65535)
    folder = serializers.CharField(required=False, allow_blank=True, max_length=255)
    protocol = serializers.ChoiceField(required=False, choices=["", *PROTOCOLS])
    auth = serializers.CharField(required=False, allow_blank=True, max_length=128)
    fetch_frequency = serializers.IntegerField(required=False, min_value=0, max_value=255)
    fetch_max = serializers.IntegerField(required=False, min_value=0, max_value=255)
    after_fetch = serializers.ChoiceField(required=False, choices=["", *POSTFETCH])
    archive_folder = serializers.CharField(required=False, allow_blank=True, max_length=255)


class SmtpInput(serializers.Serializer):
    active = serializers.BooleanField(required=False)
    host = serializers.CharField(required=False, allow_blank=True, max_length=128)
    port = serializers.IntegerField(required=False, min_value=0, max_value=65535)
    auth = serializers.CharField(required=False, allow_blank=True, max_length=128)
    allow_spoofing = serializers.BooleanField(required=False)


def account(email, kind: str) -> EmailAccount | None:
    return EmailAccount.objects.filter(email=email, type=kind).first() if email else None


def mailbox_values(a) -> dict:
    return {"active": bool(a and a.active), "host": a.host if a else "", "port": a.port if a else 0,
            "folder": (a.folder or "") if a else "", "protocol": a.protocol if a and a.protocol in PROTOCOLS else "",
            "auth": (a.auth_bk or "") if a else "", "fetch_frequency": a.fetchfreq if a else 5,
            "fetch_max": (a.fetchmax or 30) if a else 30, "after_fetch": a.postfetch if a else "",
            "archive_folder": (a.archivefolder or "") if a else ""}


def smtp_values(a) -> dict:
    return {"active": bool(a and a.active), "host": a.host if a else "", "port": a.port if a else 0,
            "auth": (a.auth_bk or "") if a else "mailbox", "allow_spoofing": bool(a and a.allow_spoofing)}


def check_mailbox(values: dict, current: str) -> None:
    def fail(name, message):
        raise invalid(f"mailbox.{name}", message)

    if values["auth"] and values["auth"] != current:
        fail("auth", "Configure Authentication")
    if values["active"]:
        for name, message in (("host", "Host name required"), ("port", "Port required"), ("protocol", "Select protocol"),
                              ("auth", "Select Authentication"), ("fetch_frequency", "Fetch interval required"),
                              ("fetch_max", "Maximum emails required"),
                              ("after_fetch", "Indicate what to do with fetched emails")):
            if not values[name]:
                fail(name, message)
        if values["protocol"] == "POP" and values["folder"]:
            fail("folder", "POP mail servers do not support folders")
    if values["after_fetch"] == "archive":
        if values["protocol"] == "POP":
            fail("after_fetch", "POP mail servers do not support folders")
        if not values["archive_folder"]:
            fail("after_fetch", "Valid folder required")
        if values["archive_folder"].lower() == values["folder"].lower():
            fail("after_fetch", "Archive folder cannot be same as fetched folder (INBOX)")


def check_smtp(values: dict, current: str) -> None:
    def fail(name, message):
        raise invalid(f"smtp.{name}", message)

    if values["auth"] and values["auth"] not in (*SMTP_ONLY_AUTH, current):
        fail("auth", "Configure Authentication")
    if values["active"]:
        for name, message in (("host", "Host name required"), ("port", "Port required"), ("auth", "Select Authentication")):
            if not values[name]:
                fail(name, message)


def blank_account(email, kind: str, now) -> EmailAccount:
    protocol = "SMTP" if kind == "smtp" else "OTHER"
    return EmailAccount(email=email, type=kind, auth_bk="", active=0, host="", port=0, protocol=protocol, encryption="AUTO",
                        fetchfreq=5, fetchmax=30, postfetch="nothing", num_errors=0, allow_spoofing=0, created=now,
                        updated=now)


class Emails(Resource):
    model = Email
    unknown = "Unknown or invalid email"
    actions = ("delete",)

    class Input(serializers.Serializer):
        email = serializers.CharField(required=False, allow_blank=True, max_length=255)
        name = serializers.CharField(required=False, allow_blank=True, max_length=255)
        department_id = serializers.IntegerField(required=False, min_value=0)
        priority_id = serializers.IntegerField(required=False, min_value=0)
        topic_id = serializers.IntegerField(required=False, min_value=0)
        disable_autoresponse = serializers.BooleanField(required=False)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
        mailbox = MailboxInput(required=False)
        smtp = SmtpInput(required=False)

    def rows(self) -> list[dict]:
        default = core("default_email_id")
        return [{"id": e.pk, "email": e.email, "name": e.name, "is_default": e.pk == default,
                 "department_id": e.dept_id or 0, "priority_id": e.priority_id or 0, "created": e.created,
                 "updated": e.updated} for e in Email.objects.order_by("email")]

    def values(self, e) -> dict:
        def ref(name):
            return (getattr(e, f"{name}_id") or 0) if e else 0

        out = {"email": e.email if e else "", "name": e.name if e else "", "department_id": ref("dept"),
               "priority_id": ref("priority"), "topic_id": ref("topic"),
               "disable_autoresponse": bool(e.noautoresp) if e else False, "notes": (e.notes or "") if e else ""}
        if e:
            out |= {"mailbox": mailbox_values(account(e, "mailbox")), "smtp": smtp_values(account(e, "smtp"))}
        return out

    def options(self) -> dict:
        default = [(0, "System Default")]
        return {
            "department_id": choices(default + list(Department.objects.filter(ispublic=1).values_list("pk", "name"))),
            "priority_id": choices(default + list(TicketPriority.objects.order_by("-priority_urgency").values_list(
                "priority_id", "priority_desc"))),
            "topic_id": choices(default + list(HelpTopic.objects.order_by("topic").values_list("pk", "topic"))),
            "mailbox.protocol": choices(PROTOCOLS.items()), "mailbox.after_fetch": choices(POSTFETCH.items()),
        }

    def details(self, e) -> dict:
        if e is None:
            return {}
        box = account(e, "mailbox")
        return {"fetching": {"errors": box.num_errors, "last_error": box.last_error_msg,
                             "last_activity": box.last_activity} if box else None}

    def address(self, obj, value: str) -> str:
        address = value.strip()
        try:
            validate_email(address)
        except ValidationError:
            raise invalid("email", "Valid email required") from None
        if Email.objects.filter(email__iexact=address).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("email", "Email already exists")
        admin = Config.objects.filter(namespace="core", key="admin_email").values_list("value", flat=True).first()
        if (admin or "").lower() == address.lower():
            raise invalid("email", "Email already used as admin email!")
        if Staff.objects.filter(email__iexact=address).exists():
            raise invalid("email", "Email in use by an agent")
        return address

    def save(self, obj, data: dict):
        values = self.values(obj) | {k: v for k, v in data.items() if k not in ("mailbox", "smtp")}
        options = self.options()
        for name in ("department_id", "priority_id", "topic_id"):
            if name in data and data[name] not in {c["id"] for c in options[name]}:
                raise invalid(name, "Select a value from the list")
        address = self.address(obj, values["email"])
        name = clean_name(values["name"], "Email", 255)
        if obj is None and ("mailbox" in data or "smtp" in data):
            raise invalid("mailbox", "Add the address first, then set up its mailbox")
        changes = {}
        for kind, read, check in (("mailbox", mailbox_values, check_mailbox), ("smtp", smtp_values, check_smtp)):
            if kind in data:
                found = account(obj, kind)
                merged = read(found) | data[kind]
                check(merged, (found.auth_bk or "") if found else "")
                changes[kind] = (found, merged)
        now = timezone.now()
        obj = obj or Email(created=now)
        obj.email, obj.name, obj.noautoresp = address, name, int(values["disable_autoresponse"])
        obj.dept_id, obj.priority_id = values["department_id"] or None, values["priority_id"] or None
        obj.topic_id, obj.notes, obj.updated = values["topic_id"] or None, self.note(values["notes"]), now
        obj.save()
        for kind, (found, v) in changes.items():
            a = found or blank_account(obj, kind, now)
            a.active, a.host, a.port = int(v["active"]), strip_tags(v["host"]).strip(), v["port"]
            a.auth_bk, a.updated = v["auth"], now
            if kind == "mailbox":
                a.folder, a.protocol = v["folder"] or None, v["protocol"] or "OTHER"
                a.fetchfreq, a.fetchmax = v["fetch_frequency"] or 5, v["fetch_max"] or 30
                a.postfetch = v["after_fetch"] or "nothing"
                a.archivefolder = v["archive_folder"] if v["after_fetch"] == "archive" else None
                a.num_errors, a.last_error, a.last_error_msg, a.last_activity = 0, None, None, None
            else:
                a.allow_spoofing = int(v["allow_spoofing"])
            a.save()
        return obj

    def delete(self, pk: int) -> None:
        e = self.find(pk)
        default = core("default_email_id")
        if e.pk in (default, core("alert_email_id")):
            raise Problem(409, "in-use", "The default and alert addresses can't be deleted")
        for a in EmailAccount.objects.filter(email=e):
            Config.objects.filter(namespace=f"email.{e.pk}.account.{a.pk}").delete()
            a.delete()
        Department.objects.filter(email_id=e.pk).update(email=default or None)
        Department.objects.filter(autoresp_email_id=e.pk).update(autoresp_email=None)
        e.delete()


RESOURCES["emails"] = Emails()
