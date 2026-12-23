"""The managed lists of the admin panel (app-manage.php), one resource each: SLA plans, banned addresses, API keys and
site pages. Every resource answers the same routes: list, empty form, add, one item, change, and bulk actions."""

import hashlib
import ipaddress
import secrets
import string
from datetime import UTC, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers, status
from rest_framework.response import Response

from osticket.models import (
    ApiKey,
    Config,
    Content,
    Department,
    FilterRule,
    HelpTopic,
    Schedule,
    Sequence,
    Sla,
    Ticket,
)

from . import banlist, kb_files, richtext
from .admin_common import AdminView, BulkInput, clean_name, each, validated
from .directory import invalid
from .i18n.current import say
from .lookups import active_departments
from .problems import Problem

SLA_ACTIVE, SLA_NO_ALERTS, SLA_TRANSIENT = 0x1, 0x4, 0x8
PAGE_TYPES = {"landing": "Landing Page", "offline": "Offline Page", "thank-you": "Thank-You Page", "other": "Other"}
SCOPES = {"read": "Read tickets", "assign": "Assign tickets", "meta": "Read help topics, departments, teams and lists",
          "manage": "Manage filters and list items"}
GRACE = {"0": 0, "1h": 3600, "24h": 86400, "7d": 604800}


def core(key: str) -> int:
    value = Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or ""
    return int(value) if value.isdigit() else 0


def choices(pairs) -> list[dict]:
    return [{"id": i, "name": n} for i, n in pairs]


class Resource:
    model = None
    unknown = "Unknown or invalid ID"
    actions = ("enable", "disable", "delete")

    def queryset(self):
        return self.model.objects.all()

    def find(self, pk: int):
        found = self.queryset().filter(pk=pk).first()
        if found is None:
            raise Problem(404, "not-found", self.unknown)
        return found

    def options(self) -> dict:
        return {}

    def details(self, obj) -> dict:
        return {}

    def form(self, obj) -> dict:
        values = self.values(obj)
        if obj is not None:
            values = {"id": obj.pk, **values}
        return {"values": values, "options": self.options(), **self.details(obj)}

    def note(self, text: str) -> str:
        return "" if richtext.is_blank(text) else richtext.clean(text)


class SlaPlans(Resource):
    model = Sla
    unknown = "Unknown or invalid SLA plan"

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
        is_active = serializers.BooleanField(required=False)
        grace_period = serializers.IntegerField(required=False, min_value=1, max_value=8760)
        schedule_id = serializers.IntegerField(required=False, min_value=0, allow_null=True)
        transient = serializers.BooleanField(required=False)
        disable_overdue_alerts = serializers.BooleanField(required=False)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)

    def rows(self) -> list[dict]:
        default = core("default_sla_id")
        return [{"id": s.pk, "name": s.name, "is_default": s.pk == default, "is_active": bool(s.flags & SLA_ACTIVE),
                 "grace_period": s.grace_period, "created": s.created, "updated": s.updated}
                for s in Sla.objects.order_by("name")]

    def values(self, s) -> dict:
        flags = s.flags if s else SLA_ACTIVE
        return {"name": s.name if s else "", "is_active": bool(flags & SLA_ACTIVE),
                "grace_period": s.grace_period if s else None, "schedule_id": (s.schedule_id or 0) if s else 0,
                "transient": bool(flags & SLA_TRANSIENT), "disable_overdue_alerts": bool(flags & SLA_NO_ALERTS),
                "notes": (s.notes or "") if s else ""}

    def options(self) -> dict:
        return {"schedule_id": choices([(0, "24/7"), *Schedule.objects.order_by("name").values_list("pk", "name")])}

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        name = clean_name(values["name"], "SLA plan", 64)
        if Sla.objects.filter(name__iexact=name).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("name", "Name already exists")
        if not values["grace_period"]:
            raise invalid("grace_period", "Grace period required")
        schedule = values["schedule_id"] or 0
        if schedule and not Schedule.objects.filter(pk=schedule).exists():
            raise invalid("schedule_id", "Unknown schedule")
        flags = obj.flags if obj else 0
        for bit, key in ((SLA_ACTIVE, "is_active"), (SLA_TRANSIENT, "transient"), (SLA_NO_ALERTS, "disable_overdue_alerts")):
            flags = flags | bit if values[key] else flags & ~bit
        now = timezone.now()
        obj = obj or Sla(created=now)
        obj.name, obj.flags, obj.grace_period = name, flags, values["grace_period"]
        obj.schedule_id, obj.notes, obj.updated = schedule or None, self.note(values["notes"]), now
        obj.save()
        return obj

    def set_enabled(self, pk: int, on: bool) -> None:
        s = self.find(pk)
        s.flags = s.flags | SLA_ACTIVE if on else s.flags & ~SLA_ACTIVE
        s.updated = timezone.now()
        s.save(update_fields=["flags", "updated"])

    def delete(self, pk: int) -> None:
        s = self.find(pk)
        default = core("default_sla_id")
        if s.pk == default:
            raise Problem(409, "in-use", "The default SLA plan can't be deleted")
        Department.objects.filter(sla_id=s.pk).update(sla=None)
        HelpTopic.objects.filter(sla_id=s.pk).update(sla=None)
        Ticket.objects.filter(sla_id=s.pk).update(sla_id=default or None)
        s.delete()


class BanRules(Resource):
    model = FilterRule
    unknown = "Unknown or invalid ban rule"

    class Input(serializers.Serializer):
        email = serializers.CharField(required=False, allow_blank=True, max_length=255)
        is_active = serializers.BooleanField(required=False)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)

    def queryset(self):
        return FilterRule.objects.filter(filter=banlist.system_list())

    def rows(self) -> list[dict]:
        return [{"id": r.pk, "email": r.val, "is_active": bool(r.isactive), "created": r.created, "updated": r.updated}
                for r in self.queryset().order_by("val")]

    def values(self, r) -> dict:
        return {"email": r.val if r else "", "is_active": bool(r.isactive) if r else True, "notes": (r.notes or "") if r else ""}

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        address = values["email"].strip()
        try:
            validate_email(address)
        except ValidationError:
            raise invalid("email", "Valid email address is required") from None
        if self.queryset().filter(what="email", val__iexact=address).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("email", "Email already in the ban list")
        now = timezone.now()
        obj = obj or FilterRule(filter=banlist.system_list(), what="email", how="equal", created=now)
        obj.val, obj.isactive, obj.notes, obj.updated = address, int(values["is_active"]), self.note(values["notes"]), now
        obj.save()
        return obj

    def set_enabled(self, pk: int, on: bool) -> None:
        r = self.find(pk)
        r.isactive, r.updated = int(on), timezone.now()
        r.save(update_fields=["isactive", "updated"])

    def delete(self, pk: int) -> None:
        self.find(pk).delete()


def valid_rule(rule: str) -> bool:
    try:
        ipaddress.ip_network(rule, strict=False) if "/" in rule else ipaddress.ip_address(rule)
    except ValueError:
        return False
    return True


def new_secret() -> str:
    return "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(48))


def hashed(secret: str) -> str:
    return "sha256:" + hashlib.sha256(secret.encode()).hexdigest()


def csv_ids(value: str | None) -> list[int]:
    return [int(v) for v in (value or "").split(",") if v.isdigit()]


class ApiKeys(Resource):
    model = ApiKey
    unknown = "Unknown or invalid API key"
    SWITCHES = ("can_create_tickets", "can_reply_tickets", "can_exec_cron")

    class Input(serializers.Serializer):
        ip_address = serializers.CharField(required=False, allow_blank=True, max_length=64)
        is_active = serializers.BooleanField(required=False)
        can_create_tickets = serializers.BooleanField(required=False)
        can_reply_tickets = serializers.BooleanField(required=False)
        can_exec_cron = serializers.BooleanField(required=False)
        scopes = serializers.ListField(required=False, child=serializers.ChoiceField(choices=list(SCOPES)))
        extra_ips = serializers.CharField(required=False, allow_blank=True, max_length=4000)
        expires = serializers.DateField(required=False, allow_null=True)
        topic_ids = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)
        department_ids = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)
        rate_limit = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=1000000)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)

    def rows(self) -> list[dict]:
        now = timezone.now()
        return [{"id": k.pk, "key_prefix": k.key_prefix or "", "ip_address": k.ipaddr, "is_active": bool(k.isactive),
                 "expired": bool(k.expires and k.expires < now), "last_used": k.last_used, "expires": k.expires,
                 "created": k.created} for k in ApiKey.objects.order_by("key_prefix", "pk")]

    def values(self, k) -> dict:
        return {"ip_address": k.ipaddr if k else "", "is_active": bool(k.isactive) if k else True,
                "can_create_tickets": bool(k.can_create_tickets) if k else True,
                "can_reply_tickets": bool(k.can_reply_tickets) if k else False,
                "can_exec_cron": bool(k.can_exec_cron) if k else False,
                "scopes": [s for s in (k.scopes or "").split(",") if s in SCOPES] if k else ["read"],
                "extra_ips": (k.extra_ips or "") if k else "",
                "expires": k.expires.date() if k and k.expires else None,
                "topic_ids": csv_ids(k.topic_ids) if k else [], "department_ids": csv_ids(k.dept_ids) if k else [],
                "rate_limit": k.rate_limit if k else None, "notes": (k.notes or "") if k else ""}

    def options(self) -> dict:
        return {"scopes": choices(SCOPES.items()),
                "topic_ids": choices(HelpTopic.objects.order_by("sort", "topic").values_list("pk", "topic")),
                "department_ids": choices((d.pk, d.name) for d in active_departments())}

    def details(self, k) -> dict:
        if k is None:
            return {}
        old = k.old_until if k.old_key and k.old_until and k.old_until > timezone.now() else None
        return {"key": {"prefix": k.key_prefix or "", "previous_key_until": old, "last_used": k.last_used,
                        "last_ip": k.last_ip, "uses": k.uses}}

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        ip = values["ip_address"].strip()
        if obj is None and not valid_rule(ip):
            raise invalid("ip_address", "Valid IP is required")
        if obj is not None and "ip_address" in data and ip != obj.ipaddr:
            raise invalid("ip_address", "The address of a key can't be changed")
        rules = values["extra_ips"].replace(",", " ").split()
        if bad := [r for r in rules if not valid_rule(r)]:
            raise invalid("extra_ips", say('%s is not a valid address or range', strip_tags(bad[0])))
        now = timezone.now()
        secret = None
        if obj is None:
            secret = new_secret()
            obj = ApiKey(ipaddr=ip, apikey=hashed(secret), key_prefix=secret[:8], created=now, uses=0, win_start=0,
                         win_count=0)
        obj.isactive, obj.notes, obj.updated = int(values["is_active"]), self.note(values["notes"]), now
        for name in self.SWITCHES:
            setattr(obj, name, int(values[name]))
        obj.scopes = ",".join(s for s in SCOPES if s in values["scopes"])
        obj.extra_ips = "\n".join(rules) or None
        obj.expires = datetime.combine(values["expires"], time(23, 59, 59), UTC) if values["expires"] else None
        obj.topic_ids = ",".join(map(str, dict.fromkeys(values["topic_ids"]))) or None
        obj.dept_ids = ",".join(map(str, dict.fromkeys(values["department_ids"]))) or None
        obj.rate_limit = values["rate_limit"] or None
        obj.save()
        obj.secret = secret
        return obj

    def set_enabled(self, pk: int, on: bool) -> None:
        k = self.find(pk)
        k.isactive = int(on)
        k.save(update_fields=["isactive"])

    def delete(self, pk: int) -> None:
        self.find(pk).delete()

    def rotate(self, pk: int, grace: int) -> dict:
        k = self.find(pk)
        secret, now = new_secret(), timezone.now()
        k.old_key, k.old_until = (k.apikey, now + timedelta(seconds=grace)) if grace else (None, None)
        k.apikey, k.key_prefix, k.updated = hashed(secret), secret[:8], now
        k.save(update_fields=["old_key", "old_until", "apikey", "key_prefix", "updated"])
        return {"secret": secret, "prefix": k.key_prefix, "previous_key_until": k.old_until}


PAGE_FILES = "P"  # the attachment type of a site page


def page_base(pk: int) -> str:
    return f"/api/v1/pages/{pk}"


class PageAttachment(AdminView):
    def get(self, request, pk: int, attachment_id: int):
        return kb_files.serve(PAGE_FILES, pk, attachment_id)


class Pages(Resource):
    model = Content
    unknown = "Unknown or invalid site page"

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
        type = serializers.ChoiceField(required=False, choices=list(PAGE_TYPES))
        is_active = serializers.BooleanField(required=False)
        body = serializers.CharField(required=False, allow_blank=True, max_length=1_000_000)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
        new_files = serializers.ListField(required=False, child=serializers.CharField(max_length=200))

    def details(self, p) -> dict:
        return {"files": kb_files.listed(PAGE_FILES, p.pk, page_base(p.pk))} if p else {}

    def queryset(self):
        return Content.objects.filter(type__in=PAGE_TYPES)

    def find(self, pk: int):
        """Also a system text (an e-mail or screen of the sign-in pages), which the list does not show."""
        found = Content.objects.filter(pk=pk).first()
        if found is None:
            raise Problem(404, "not-found", self.unknown)
        return found

    def used(self) -> set[int]:
        defaults = {core(k) for k in ("landing_page_id", "offline_page_id", "thank-you_page_id")}
        return defaults | set(HelpTopic.objects.values_list("page_id", flat=True))

    def rows(self) -> list[dict]:
        used = self.used()
        return [{"id": p.pk, "name": p.name, "type": p.type, "is_active": bool(p.isactive), "in_use": p.pk in used,
                 "created": p.created, "updated": p.updated} for p in self.queryset().order_by("name")]

    def values(self, p) -> dict:
        return {"name": p.name if p else "", "type": p.type if p else "other", "is_active": bool(p.isactive) if p else True,
                "body": kb_files.viewable(p.body, PAGE_FILES, p.pk, page_base(p.pk)) if p else "",
                "notes": (p.notes or "") if p else ""}

    def options(self) -> dict:
        return {"type": choices(PAGE_TYPES.items())}

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        system = obj is not None and obj.type not in PAGE_TYPES
        if system and (values["type"] != obj.type or not values["is_active"]):
            raise invalid("type", "A system page keeps its type and stays active")
        name = clean_name(values["name"], "Page", 255)
        if not system and Content.objects.filter(name__iexact=name).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("name", "Name already exists")
        if obj and not values["is_active"] and obj.pk in self.used():
            raise invalid("is_active", "A page currently in-use CANNOT be disabled!")
        if richtext.is_blank(values["body"]):
            raise invalid("body", "Page body is required")
        now = timezone.now()
        obj = obj or Content(created=now)
        obj.name, obj.type, obj.isactive = name, values["type"], int(values["is_active"])
        if "body" in data:
            obj.body = kb_files.stored(data["body"], PAGE_FILES, obj.pk, page_base(obj.pk)) if obj.pk else richtext.clean(data["body"])
        obj.notes, obj.updated = self.note(values["notes"]), now
        obj.save()
        if "body" in data or data.get("new_files"):
            kb_files.save(PAGE_FILES, obj.pk, [obj.body], data.get("new_files") or [], None)
        return obj

    def set_enabled(self, pk: int, on: bool) -> None:
        p = self.listed(pk)
        if not on and p.pk in self.used():
            raise Problem(409, "in-use", "A page currently in-use CANNOT be disabled!")
        p.isactive, p.updated = int(on), timezone.now()
        p.save(update_fields=["isactive", "updated"])

    def listed(self, pk: int):
        return super().find(pk)

    def delete(self, pk: int) -> None:
        p = self.listed(pk)
        if p.pk in self.used():
            raise Problem(409, "in-use", "The page is in use")
        kb_files.delete(PAGE_FILES, p.pk)
        p.delete()


INTERNAL_SEQUENCE = 0x1  # Sequence::FLAG_INTERNAL: the ones an installation starts with


class Sequences(Resource):
    """The counters behind ticket and task numbers; how a number looks is the format of the setting or help topic."""

    model = Sequence
    unknown = "Unknown or invalid sequence"
    actions = ("delete",)

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=255)
        next = serializers.IntegerField(required=False, min_value=1, max_value=10**15)
        increment = serializers.IntegerField(required=False, min_value=1, max_value=1_000_000)
        padding = serializers.CharField(required=False, allow_blank=True, max_length=1, trim_whitespace=False)

    def used(self) -> set[int]:
        ids = {core("ticket_sequence_id"), core("task_sequence_id")}
        ids |= set(HelpTopic.objects.values_list("sequence_id", flat=True))
        return {int(i) for i in ids if str(i or "").isdigit()}

    def rows(self) -> list[dict]:
        used = self.used()
        return [{"id": s.pk, "name": s.name or "", "next": s.next, "increment": s.increment or 1,
                 "padding": s.padding or "0", "in_use": s.pk in used, "built_in": bool((s.flags or 0) & INTERNAL_SEQUENCE),
                 "updated": s.updated} for s in Sequence.objects.order_by("name", "pk")]

    def values(self, s) -> dict:
        return {"name": (s.name or "") if s else "", "next": s.next if s else 1,
                "increment": (s.increment or 1) if s else 1, "padding": (s.padding or "0") if s else "0"}

    @transaction.atomic
    def save(self, obj, data: dict):
        if obj is not None:  # a ticket opened meanwhile must not have its number handed out again
            obj = Sequence.objects.select_for_update().get(pk=obj.pk)
        values = self.values(obj) | data
        name = clean_name(values["name"], "Sequence", 64)
        if Sequence.objects.filter(name__iexact=name).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("name", "Name already exists")
        obj = obj or Sequence(flags=0)
        obj.name, obj.next, obj.increment = name, values["next"], values["increment"]
        obj.padding, obj.updated = values["padding"] or "0", timezone.now()
        obj.save()
        return obj

    def delete(self, pk: int) -> None:
        s = self.find(pk)
        if (s.flags or 0) & INTERNAL_SEQUENCE:
            raise Problem(409, "built-in", "A built-in sequence cannot be deleted")
        if s.pk in self.used():
            raise Problem(409, "in-use", "The sequence is in use")
        s.delete()


RESOURCES = {"sla-plans": SlaPlans(), "ban-rules": BanRules(), "api-keys": ApiKeys(), "pages": Pages(),
             "sequences": Sequences()}


class Bulk(BulkInput):
    action = serializers.ChoiceField(choices=("enable", "disable", "archive", "delete"))


def saved(resource: Resource, obj, request) -> dict:
    data = validated(resource.Input, request)
    with transaction.atomic():
        obj = resource.save(obj, data)
    out = resource.form(resource.find(obj.pk))
    if secret := getattr(obj, "secret", None):
        out["secret"] = secret  # shown once: only the hash is stored
    return out


class ResourceList(AdminView):
    def get(self, request, resource):
        return Response({"results": RESOURCES[resource].rows()})

    def post(self, request, resource):
        return Response(saved(RESOURCES[resource], None, request), status=status.HTTP_201_CREATED)


class ResourceForm(AdminView):
    def get(self, request, resource):
        return Response(RESOURCES[resource].form(None))


class ResourceDetail(AdminView):
    def get(self, request, resource, pk: int):
        kind = RESOURCES[resource]
        return Response(kind.form(kind.find(pk)))

    def patch(self, request, resource, pk: int):
        kind = RESOURCES[resource]
        return Response(saved(kind, kind.find(pk), request))


class ResourceBulk(AdminView):
    def post(self, request, resource):
        kind, data = RESOURCES[resource], validated(Bulk, request)
        if data["action"] not in kind.actions:
            raise invalid("action", "Unknown action")

        def act(pk):
            with transaction.atomic():
                if data["action"] == "delete":
                    kind.delete(pk)
                elif data["action"] == "archive":
                    kind.archive(pk)
                else:
                    kind.set_enabled(pk, data["action"] == "enable")

        return Response(each(data["ids"], act))


class RotateInput(serializers.Serializer):
    grace = serializers.ChoiceField(required=False, choices=list(GRACE))


class ApiKeyRotate(AdminView):
    def post(self, request, pk: int):
        grace = GRACE[validated(RotateInput, request).get("grace", "0")]
        with transaction.atomic():
            return Response(RESOURCES["api-keys"].rotate(pk, grace))
