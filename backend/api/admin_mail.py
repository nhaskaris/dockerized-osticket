"""E-mail template sets, their messages, and outgoing webhooks (class.template.php, class.webhook.php)."""

from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from osticket.models import (
    Attachment,
    Config,
    Department,
    EmailTemplate,
    EmailTemplateGroup,
    HelpTopic,
    Webhook,
    WebhookDelivery,
)

from . import richtext
from .admin_common import AdminView, clean_name, validated
from .admin_manage import RESOURCES, Resource, choices, core
from .admin_settings import installed_languages
from .directory import invalid
from .languages import describe
from .problems import Problem
from .stock_templates import stock
from .webhooks import EVENT_COLUMNS, topic_ids

TEMPLATE_GROUPS = {
    "Ticket End-User Email Templates": {
        "ticket.autoresp": "New Ticket Auto-response", "ticket.autoreply": "New Ticket Auto-reply",
        "message.autoresp": "New Message Auto-response", "ticket.notice": "New Ticket Notice",
        "ticket.overlimit": "Overlimit Notice", "ticket.reply": "Response/Reply Template",
        "ticket.activity.notice": "New Activity Notice"},
    "Ticket Agent Email Templates": {
        "ticket.alert": "New Ticket Alert", "message.alert": "New Message Alert", "note.alert": "Internal Activity Alert",
        "assigned.alert": "Ticket Assignment Alert", "transfer.alert": "Ticket Transfer Alert",
        "ticket.overdue": "Overdue Ticket Alert"},
    "Task Email Templates": {
        "task.alert": "New Task Alert", "task.activity.notice": "New Activity Notice",
        "task.activity.alert": "New Activity Alert", "task.assignment.alert": "Task Assignment Alert",
        "task.transfer.alert": "Task Transfer Alert", "task.overdue.alert": "Overdue Task Alert"},
}
TEMPLATE_CODES = {code: name for group in TEMPLATE_GROUPS.values() for code, name in group.items()}


class TemplateSets(Resource):
    model = EmailTemplateGroup
    unknown = "Unknown or invalid template set"

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
        is_active = serializers.BooleanField(required=False)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
        clone_from = serializers.IntegerField(required=False, min_value=0)
        language = serializers.CharField(required=False, max_length=16)

    def in_use(self) -> set[int]:
        return {core("default_template_id"), *Department.objects.values_list("tpl_id", flat=True)}

    def rows(self) -> list[dict]:
        used, default = self.in_use(), core("default_template_id")
        return [{"id": g.pk, "name": g.name, "is_default": g.pk == default, "in_use": g.pk in used,
                 "is_active": bool(g.isactive), "created": g.created, "updated": g.updated}
                for g in EmailTemplateGroup.objects.order_by("name")]

    def values(self, g) -> dict:
        language = g.lang if g else Config.objects.filter(namespace="core", key="system_language").values_list(
            "value", flat=True).first() or "en_US"
        return {"name": g.name if g else "", "is_active": bool(g.isactive) if g else False,
                "notes": (g.notes or "") if g else "", "language": language}

    def options(self) -> dict:
        return {"clone_from": choices([(0, "Stock Templates"), *EmailTemplateGroup.objects.order_by("name").values_list(
                    "pk", "name")]),
                "language": choices((c, describe(c)) for c in installed_languages())}

    def details(self, g) -> dict:
        if g is None:
            return {}
        saved = dict(EmailTemplate.objects.filter(tpl=g).values_list("code_name", "updated"))
        return {"templates": [{"group": group, "code": code, "name": name, "updated": saved.get(code)}
                              for group, names in TEMPLATE_GROUPS.items() for code, name in names.items()]}

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        name = clean_name(values["name"], "Template set", 32)
        if EmailTemplateGroup.objects.filter(name__iexact=name).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("name", "Template name already exists")
        if obj and not values["is_active"] and obj.pk in self.in_use():
            raise invalid("is_active", "In-use template set cannot be disabled!")
        if obj and ("language" in data and data["language"] != obj.lang or "clone_from" in data):
            raise invalid("language", "The language and source of a set are chosen when it is made")
        if not obj and values["language"] not in installed_languages():
            raise invalid("language", "Select an installed language")
        source = None
        if not obj and data.get("clone_from"):
            source = EmailTemplateGroup.objects.filter(pk=data["clone_from"]).first()
            if source is None:
                raise invalid("clone_from", "Invalid template set specified")
        now = timezone.now()
        obj = obj or EmailTemplateGroup(created=now, lang=source.lang if source else values["language"])
        obj.name, obj.isactive, obj.notes, obj.updated = name, int(values["is_active"]), self.note(values["notes"]), now
        obj.save()
        if source:
            EmailTemplate.objects.bulk_create(
                EmailTemplate(tpl=obj, code_name=t.code_name, subject=t.subject, body=t.body, created=now, updated=now)
                for t in EmailTemplate.objects.filter(tpl=source))
        return obj

    def set_enabled(self, pk: int, on: bool) -> None:
        g = self.find(pk)
        if not on and g.pk in self.in_use():
            raise Problem(409, "in-use", "In-use template set cannot be disabled!")
        g.isactive, g.updated = int(on), timezone.now()
        g.save(update_fields=["isactive", "updated"])

    def delete(self, pk: int) -> None:
        g = self.find(pk)
        if g.pk in self.in_use():
            raise Problem(409, "in-use", "The template set is in use")
        templates = EmailTemplate.objects.filter(tpl=g)
        Attachment.objects.filter(type="T", object_id__in=list(templates.values_list("pk", flat=True))).delete()
        templates.delete()
        g.delete()


class Webhooks(Resource):
    model = Webhook
    unknown = "Unknown or invalid webhook"

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=255)
        is_active = serializers.BooleanField(required=False)
        url = serializers.CharField(required=False, allow_blank=True, max_length=2048)
        headers = serializers.CharField(required=False, allow_blank=True, max_length=4000)
        timeout = serializers.IntegerField(required=False, min_value=1, max_value=60)
        max_retries = serializers.IntegerField(required=False, min_value=0, max_value=10)
        topic_ids = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)
        events = serializers.ListField(required=False, child=serializers.ChoiceField(choices=list(EVENT_COLUMNS)))

    def rows(self) -> list[dict]:
        return [{"id": w.pk, "name": w.name, "url": w.url, "is_active": bool(w.status), "events": self.events(w),
                 "topic_ids": topic_ids(w.topic_ids)} for w in Webhook.objects.order_by("name")]

    def events(self, w) -> list[str]:
        return [event for event, column in EVENT_COLUMNS.items() if getattr(w, column)]

    def values(self, w) -> dict:
        return {"name": w.name if w else "", "is_active": bool(w.status) if w else True, "url": w.url if w else "",
                "headers": (w.headers or "") if w else "", "timeout": w.timeout if w else 10,
                "max_retries": w.max_retries if w else 3, "topic_ids": topic_ids(w.topic_ids) if w else [],
                "events": self.events(w) if w else []}

    def options(self) -> dict:
        return {"events": choices((e, e) for e in EVENT_COLUMNS),
                "topic_ids": choices(HelpTopic.objects.order_by("sort", "topic").values_list("pk", "topic"))}

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        name = clean_name(values["name"], "Webhook", 255)
        url = values["url"].strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise invalid("url", "Enter a full http(s) address")
        now = timezone.now()
        obj = obj or Webhook(created=now, method="POST")
        obj.name, obj.url, obj.status, obj.headers = name, url, int(values["is_active"]), values["headers"]
        obj.timeout, obj.max_retries, obj.updated = values["timeout"], values["max_retries"], now
        obj.topic_ids = ",".join(map(str, sorted(set(values["topic_ids"]))))
        for event, column in EVENT_COLUMNS.items():
            setattr(obj, column, int(event in values["events"]))
        obj.save()
        return obj

    def set_enabled(self, pk: int, on: bool) -> None:
        w = self.find(pk)
        w.status, w.updated = int(on), timezone.now()
        w.save(update_fields=["status", "updated"])

    def delete(self, pk: int) -> None:
        w = self.find(pk)
        WebhookDelivery.objects.filter(webhook=w).delete()
        w.delete()


RESOURCES.update({"template-sets": TemplateSets(), "webhooks": Webhooks()})


class TemplateInput(serializers.Serializer):
    subject = serializers.CharField(max_length=255)
    body = serializers.CharField(max_length=1_000_000)


class Template(AdminView):
    def find(self, pk: int, name: str):
        group = RESOURCES["template-sets"].find(pk)
        if name not in TEMPLATE_CODES:
            raise Problem(404, "not-found", "Unknown or invalid message template")
        return group, EmailTemplate.objects.filter(tpl=group, code_name=name).first()

    def answer(self, group, name: str, template) -> Response:
        subject, body = (template.subject, template.body) if template else stock(group.lang, name) or ("", "")
        return Response({"set": {"id": group.pk, "name": group.name}, "code": name, "name": TEMPLATE_CODES[name],
                         "saved": template is not None, "values": {"subject": subject, "body": body}})

    def get(self, request, pk: int, name: str):
        group, template = self.find(pk, name)
        return self.answer(group, name, template)

    @transaction.atomic
    def put(self, request, pk: int, name: str):
        group, template = self.find(pk, name)
        data = validated(TemplateInput, request)
        if richtext.is_blank(data["body"]):
            raise invalid("body", "Message body is required")
        now = timezone.now()
        template = template or EmailTemplate(tpl=group, code_name=name, created=now)
        template.subject, template.body, template.updated = data["subject"], richtext.clean(data["body"]), now
        template.save()
        return self.answer(group, name, template)
