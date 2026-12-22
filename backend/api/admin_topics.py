"""Help topics (class.topic.php)."""

import json
import re

from django.utils import timezone
from rest_framework import serializers

from osticket.models import (
    Config,
    Content,
    FaqTopic,
    Filter,
    FilterAction,
    Form,
    FormField,
    HelpTopic,
    HelpTopicForm,
    Sequence,
    Sla,
    Staff,
    Team,
    Ticket,
    TicketPriority,
    TicketStatus,
)

from .admin_common import clean_name, full_name
from .admin_manage import RESOURCES, Resource, choices, core
from .directory import invalid
from .lookups import active_departments
from .problems import Problem

CUSTOM_NUMBERS, ACTIVE, ARCHIVED = 0x1, 0x2, 0x4
FILTER_INACTIVE_TOPIC = 0x1
FORM_DELETED = 0x1


def state(topic: HelpTopic) -> str:
    flags = topic.flags or 0
    return "active" if flags & ACTIVE else "archived" if flags & ARCHIVED else "disabled"


def with_state(flags: int, value: str) -> int:
    return flags & ~(ACTIVE | ARCHIVED) | {"active": ACTIVE, "archived": ARCHIVED, "disabled": 0}[value]


def full_names(topics: list[HelpTopic]) -> dict[int, str]:
    by_id = {t.pk: t for t in topics}

    def name(topic, seen):
        parent = by_id.get(topic.topic_pid_id)
        if parent is None or parent.pk in seen:
            return topic.topic
        return f"{name(parent, seen | {parent.pk})} / {topic.topic}"

    return {t.pk: name(t, {t.pk}) for t in topics}


def flag_filters(topic_id: int, inactive: bool) -> None:
    """Ticket filters that send tickets to a topic are marked while the topic can't be used."""
    wanted = json.dumps({"topic_id": topic_id}, separators=(",", ":"))
    ids = FilterAction.objects.filter(type="topic", configuration=wanted).values_list("filter_id", flat=True)
    for f in Filter.objects.filter(pk__in=list(ids)):
        flags = f.flags or 0
        f.flags = flags | FILTER_INACTIVE_TOPIC if inactive else flags & ~FILTER_INACTIVE_TOPIC
        f.save(update_fields=["flags"])


def sort_topics() -> None:
    """Alphabetical order, numbered names first by their number (Topic::updateSortOrder); manual order is left alone."""
    mode = Config.objects.filter(namespace="core", key="help_topic_sort_mode").values_list("value", flat=True).first()
    if mode and mode != "a":
        return
    topics = list(HelpTopic.objects.all())
    names = full_names(topics)

    def key(topic):
        number = re.match(r"\s*(\d+)\s*[.\-\s]", names[topic.pk])
        return (0, int(number[1]), names[topic.pk]) if number else (1, 0, names[topic.pk])

    for position, topic in enumerate(sorted(topics, key=key), 1):
        if topic.sort != position:
            HelpTopic.objects.filter(pk=topic.pk).update(sort=position)


def usable_forms():
    return [form for form in Form.objects.filter(type__in=("G", "T")).order_by("title") if not form.flags & FORM_DELETED]


class TopicFormInput(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    disabled_fields = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)


class HelpTopics(Resource):
    model = HelpTopic
    unknown = "Unknown or invalid help topic"
    actions = ("enable", "disable", "archive", "delete")

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
        status = serializers.ChoiceField(required=False, choices=("active", "disabled", "archived"))
        is_public = serializers.BooleanField(required=False)
        parent_id = serializers.IntegerField(required=False, min_value=0)
        not_selectable = serializers.BooleanField(required=False)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
        department_id = serializers.IntegerField(required=False, min_value=0)
        custom_numbers = serializers.BooleanField(required=False)
        number_format = serializers.CharField(required=False, allow_blank=True, max_length=32)
        sequence_id = serializers.IntegerField(required=False, min_value=0)
        status_id = serializers.IntegerField(required=False, min_value=0)
        priority_id = serializers.IntegerField(required=False, min_value=0)
        sla_id = serializers.IntegerField(required=False, min_value=0)
        page_id = serializers.IntegerField(required=False, min_value=0)
        agent_id = serializers.IntegerField(required=False, min_value=0)
        team_id = serializers.IntegerField(required=False, min_value=0)
        disable_autoresponse = serializers.BooleanField(required=False)
        forms = TopicFormInput(required=False, many=True)

    def rows(self) -> list[dict]:
        topics = list(HelpTopic.objects.select_related("dept", "priority").order_by("sort", "topic"))
        names, default = full_names(topics), core("default_help_topic")
        return [{"id": t.pk, "name": names[t.pk], "is_default": t.pk == default, "status": state(t),
                 "is_public": bool(t.ispublic), "priority": t.priority.priority_desc if t.priority else "",
                 "department": t.dept.name if t.dept else "", "created": t.created, "updated": t.updated}
                for t in topics]

    def forms_of(self, topic) -> list[dict]:
        if topic is None:
            return [{"id": form.pk, "disabled_fields": []} for form in usable_forms() if form.type == "T"]
        out = []
        for link in HelpTopicForm.objects.filter(topic=topic).order_by("sort", "pk"):
            try:
                off = [int(i) for i in json.loads(link.extra or "{}").get("disable") or []]
            except (ValueError, AttributeError, TypeError):
                off = []
            out.append({"id": link.form_id, "disabled_fields": off})
        return out

    def values(self, t) -> dict:
        def ref(name):
            return (getattr(t, f"{name}_id") or 0) if t else 0

        return {"name": t.topic if t else "", "status": state(t) if t else "active",
                "is_public": bool(t.ispublic) if t else True, "parent_id": ref("topic_pid"),
                "not_selectable": bool(t.not_selectable) if t else False, "notes": (t.notes or "") if t else "",
                "department_id": ref("dept"), "custom_numbers": bool((t.flags or 0) & CUSTOM_NUMBERS) if t else False,
                "number_format": (t.number_format or "") if t else "", "sequence_id": ref("sequence"),
                "status_id": ref("status"), "priority_id": ref("priority"), "sla_id": ref("sla"), "page_id": ref("page"),
                "agent_id": ref("staff"), "team_id": ref("team"),
                "disable_autoresponse": bool(t.noautoresp) if t else False, "forms": self.forms_of(t)}

    def options(self) -> dict:
        topics = list(HelpTopic.objects.all())
        default = [(0, "System Default")]
        return {
            "parent_id": choices([(0, "Top-Level Topic"), *sorted(full_names(topics).items(), key=lambda i: i[1])]),
            "department_id": choices(default + [(d.pk, d.name) for d in active_departments()]),
            "sequence_id": choices([(0, "Random"), *Sequence.objects.order_by("name").values_list("pk", "name")]),
            "status_id": choices(default + list(TicketStatus.objects.filter(state="open").values_list("pk", "name"))),
            "priority_id": choices(default + list(TicketPriority.objects.values_list("priority_id", "priority_desc"))),
            "sla_id": choices(default + list(Sla.objects.order_by("name").values_list("pk", "name"))),
            "page_id": choices(default + list(Content.objects.filter(type="thank-you", isactive=1).values_list("pk", "name"))),
            "agent_id": choices([(0, "Unassigned")] + [(s.pk, full_name(s)) for s in Staff.objects.filter(isactive=1)]),
            "team_id": choices([(0, "Unassigned"), *Team.objects.order_by("name").values_list("pk", "name")]),
        }

    def details(self, t) -> dict:
        fields: dict[int, list[dict]] = {}
        for field in FormField.objects.order_by("sort", "pk"):
            fields.setdefault(field.form_id, []).append({"id": field.pk, "label": field.label, "type": field.type})
        return {"available_forms": [{"id": f.pk, "title": f.title, "type": f.type, "fields": fields.get(f.pk, [])}
                                    for f in usable_forms()]}

    def check_choices(self, data: dict) -> None:
        options = self.options()
        for name, allowed in options.items():
            if name in data and data[name] not in {c["id"] for c in allowed}:
                raise invalid(name, "Select a value from the list")

    def check_parent(self, obj, parent_id: int) -> None:
        seen = set()
        while parent_id and obj is not None and parent_id not in seen:
            if parent_id == obj.pk:
                raise invalid("parent_id", "A topic can't be placed under itself")
            seen.add(parent_id)
            parent_id = HelpTopic.objects.filter(pk=parent_id).values_list("topic_pid_id", flat=True).first()

    def keeps_one(self, obj, public: bool) -> bool:
        """True when another active (and, if asked, public) topic remains besides this one."""
        others = HelpTopic.objects.exclude(pk=obj.pk)
        return any((t.flags or 0) & ACTIVE and (t.ispublic or not public) for t in others)

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        self.check_choices(data)
        name = clean_name(values["name"], "Help topic", 128)
        if len(name) < 5:
            raise invalid("name", "Topic is too short. Five characters minimum")
        parent = values["parent_id"]
        self.check_parent(obj, parent)
        siblings = HelpTopic.objects.filter(topic__iexact=name).exclude(pk=obj.pk if obj else None)
        if any((t.topic_pid_id or 0) == parent for t in siblings):
            raise invalid("name", "Topic already exists")
        if values["custom_numbers"] and "#" not in values["number_format"]:
            raise invalid("number_format", "Ticket number format requires at least one hash character (#)")
        if values["agent_id"] and values["team_id"]:
            if "agent_id" in data and "team_id" in data:
                raise invalid("team_id", "Assign to an agent or a team, not both")
            values["team_id" if "agent_id" in data else "agent_id"] = 0
        if obj and (obj.flags or 0) & ACTIVE:
            if values["status"] != "active" and not self.keeps_one(obj, public=False):
                raise invalid("status", "At least one Topic must be Active")
            if not values["is_public"] and obj.ispublic and not self.keeps_one(obj, public=True):
                raise invalid("is_public", "At least one Topic must be Public")
        known = {f.pk: f for f in usable_forms()}
        if "forms" in data and any(f["id"] not in known for f in values["forms"]):
            raise invalid("forms", "Unknown form")
        now = timezone.now()
        new = obj is None
        obj = obj or HelpTopic(created=now, flags=0, sort=0)
        obj.topic, obj.ispublic, obj.not_selectable = name, int(values["is_public"]), int(values["not_selectable"])
        obj.topic_pid_id, obj.dept_id = parent or None, values["department_id"] or None
        obj.status_id, obj.priority_id = values["status_id"] or None, values["priority_id"] or None
        obj.sla_id, obj.page_id = values["sla_id"] or None, values["page_id"] or None
        obj.staff_id, obj.team_id = values["agent_id"] or None, values["team_id"] or None
        obj.sequence_id = (values["sequence_id"] or None) if values["custom_numbers"] else None
        obj.number_format, obj.noautoresp = values["number_format"], int(values["disable_autoresponse"])
        flags = with_state(obj.flags or 0, values["status"])
        obj.flags = flags | CUSTOM_NUMBERS if values["custom_numbers"] else flags & ~CUSTOM_NUMBERS
        obj.notes, obj.updated = self.note(values["notes"]), now
        obj.save()
        flag_filters(obj.pk, values["status"] != "active")
        if new or "forms" in data:
            self.save_forms(obj, values["forms"], known)
        sort_topics()
        return obj

    def save_forms(self, topic, wanted: list[dict], known: dict) -> None:
        old = {link.form_id: link for link in HelpTopicForm.objects.filter(topic=topic)}
        kept = []
        for position, item in enumerate({f["id"]: f for f in wanted}.values(), 1):
            link = old.get(item["id"]) or HelpTopicForm(topic=topic, form_id=item["id"])
            link.sort = position
            link.extra = json.dumps({"disable": item.get("disabled_fields", [])}, separators=(",", ":"))
            link.save()
            kept.append(link.pk)
        ticket_forms = [pk for pk, form in known.items() if form.type == "T"]
        HelpTopicForm.objects.filter(topic=topic).exclude(pk__in=kept).exclude(form_id__in=ticket_forms).delete()

    def set_state(self, pk: int, value: str) -> None:
        topic = self.find(pk)
        if value != "active":
            if topic.pk == core("default_help_topic"):
                raise Problem(409, "in-use", "The default help topic must stay active")
            if (topic.flags or 0) & ACTIVE and not self.keeps_one(topic, public=False):
                raise Problem(409, "in-use", "At least one Topic must be Active")
        topic.flags, topic.updated = with_state(topic.flags or 0, value), timezone.now()
        topic.save(update_fields=["flags", "updated"])
        flag_filters(topic.pk, value != "active")

    def set_enabled(self, pk: int, on: bool) -> None:
        self.set_state(pk, "active" if on else "disabled")

    def archive(self, pk: int) -> None:
        self.set_state(pk, "archived")

    def delete(self, pk: int) -> None:
        topic = self.find(pk)
        if topic.pk == core("default_help_topic"):
            raise Problem(409, "in-use", "The default help topic can't be deleted")
        if (topic.flags or 0) & ACTIVE and not self.keeps_one(topic, public=False):
            raise Problem(409, "in-use", "At least one Topic must be Active")
        HelpTopic.objects.filter(topic_pid_id=topic.pk).update(topic_pid=None)
        FaqTopic.objects.filter(topic_id=topic.pk).delete()
        HelpTopicForm.objects.filter(topic=topic).delete()
        Ticket.objects.filter(topic_id=topic.pk).update(topic_id=None)
        topic.delete()


RESOURCES["help-topics"] = HelpTopics()
