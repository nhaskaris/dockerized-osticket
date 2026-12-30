"""Ticket filters (class.filter.php, class.filter_action.php): their rules and actions. Saving replaces both lists."""

import json
import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone
from rest_framework import serializers

from osticket.models import (
    CannedResponse,
    Email,
    Filter,
    FilterAction,
    FilterRule,
    Form,
    FormField,
    HelpTopic,
    Sla,
    Staff,
    Team,
    TicketPriority,
    TicketStatus,
)

from . import banlist
from .admin_common import clean_name, full_name
from .admin_manage import RESOURCES, Resource, choices
from .directory import invalid
from .filters import _config, _preg
from .i18n import N_
from .i18n.current import say, tr
from .lookups import active_departments

TARGETS = {"Any": "Any", "Web": "Web Forms", "API": "API Calls", "Email": "Emails"}
MATCH_TYPES = {"equal": "Equal", "not_equal": "Not Equal", "contains": "Contains", "dn_contain": "Does Not Contain",
               "starts": "Starts With", "ends": "Ends With", "match": "Matches Regex", "not_match": "Does Not Match Regex"}
MATCH_FIELDS = {"name": "Name", "email": "Email", "reply-to": "Reply-To Email", "reply-to-name": "Reply-To Name",
                "addressee": "Addressee (To and Cc)"}
# action type -> (its setting, what it may be); None: it has no setting
ACTIONS = {
    "reject": (N_("Reject Ticket"), None, None),
    "replyto": (N_("Use Reply-To Email"), None, None),
    "noresp": (N_("Disable auto-response"), None, None),
    "canned": (N_("Auto-Response: canned response"), "canned_id",
               lambda: CannedResponse.objects.order_by("title").values_list("pk", "title")),
    "dept": (N_("Set Department"), "dept_id", lambda: [(d.pk, d.name) for d in active_departments()]),
    "pri": (N_("Set Priority"), "priority", lambda: TicketPriority.objects.values_list("priority_id", "priority_desc")),
    "sla": (N_("Set SLA Plan"), "sla_id", lambda: Sla.objects.order_by("name").values_list("pk", "name")),
    "team": (N_("Assign Team"), "team_id", lambda: Team.objects.order_by("name").values_list("pk", "name")),
    "agent": (N_("Assign Agent"), "staff_id", lambda: [(s.pk, full_name(s)) for s in Staff.objects.filter(isactive=1)]),
    "topic": (N_("Set Help Topic"), "topic_id",
              lambda: [(t.pk, t.topic) for t in HelpTopic.objects.order_by("topic") if (t.flags or 0) & 0x2]),
    "status": (N_("Set Ticket Status"), "status_id", lambda: TicketStatus.objects.values_list("pk", "name")),
    "email": (N_("Send an Email"), None, None),
}


def match_fields() -> dict[str, str]:
    forms = dict(Form.objects.filter(type__in=("U", "T", "G")).values_list("pk", "title"))
    fields = FormField.objects.filter(form_id__in=forms).exclude(type__in=("break", "info")).order_by("form_id", "sort")
    return MATCH_FIELDS | {"topicId": N_("Help Topic")} | {f"field.{f.pk}": f"{forms[f.form_id]} / {f.label}" for f in fields}


def pattern(value: str) -> str:
    """A bare expression is wrapped as /…/iu, as osTicket does."""
    if _preg(" ", value) is False:
        wrapped = f"/{value}/iu"
        if _preg(" ", wrapped) is not False:
            return wrapped
        raise invalid("rules", "Regex compile error")
    return value


class RuleInput(serializers.Serializer):
    field = serializers.CharField(max_length=32)
    how = serializers.ChoiceField(choices=list(MATCH_TYPES))
    value = serializers.CharField(max_length=255)


class ActionInput(serializers.Serializer):
    type = serializers.ChoiceField(choices=list(ACTIONS))
    settings = serializers.DictField(required=False)


class Filters(Resource):
    model = Filter
    unknown = "Unknown or invalid ticket filter"

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=1000)
        order = serializers.IntegerField(required=False, min_value=1, max_value=999)
        stop_on_match = serializers.BooleanField(required=False)
        is_active = serializers.BooleanField(required=False)
        target = serializers.CharField(required=False, allow_blank=True, max_length=16)
        match_all = serializers.BooleanField(required=False)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
        rules = RuleInput(required=False, many=True)
        actions = ActionInput(required=False, many=True)

    def queryset(self):
        return Filter.objects.exclude(name=banlist.NAME)

    def target(self, f) -> str:
        if f is None:
            return ""
        return str(f.email_id) if f.target == "Email" and f.email_id else f.target

    def rows(self) -> list[dict]:
        return [{"id": f.pk, "name": f.name, "is_active": bool(f.isactive), "order": f.execorder,
                 "rules": FilterRule.objects.filter(filter=f).count(), "target": self.target(f), "created": f.created,
                 "updated": f.updated} for f in self.queryset().order_by("execorder", "name")]

    def values(self, f) -> dict:
        rules = [{"field": r.what, "how": r.how, "value": r.val}
                 for r in FilterRule.objects.filter(filter=f).order_by("pk")] if f else []
        actions = [{"type": a.type, "settings": _config(a)}
                   for a in FilterAction.objects.filter(filter=f).order_by("sort", "pk")] if f else []
        return {"name": f.name if f else "", "order": f.execorder if f else None,
                "stop_on_match": bool(f.stop_onmatch) if f else False, "is_active": bool(f.isactive) if f else False,
                "target": self.target(f), "match_all": bool(f.match_all_rules) if f else True,
                "notes": (f.notes or "") if f else "", "rules": rules, "actions": actions}

    def options(self) -> dict:
        emails = [(str(e.pk), f"{e.name} <{e.email}>" if e.name else e.email) for e in Email.objects.order_by("name")]
        return {"target": choices([*TARGETS.items(), *emails]), "rule_fields": choices(match_fields().items()),
                "rule_types": choices(MATCH_TYPES.items())}

    def details(self, f) -> dict:
        types = []
        for code, (name, key, source) in ACTIONS.items():
            entry = {"type": code, "name": name, "multiple": code == "email"}
            if key:
                entry["setting"] = {"name": key, "choices": choices(source())}
            types.append(entry)
        return {"action_types": types}

    def settings_of(self, kind: str, given: dict) -> dict:
        if kind == "email":
            out = {k: str(given.get(k) or "").strip() for k in ("recipients", "subject", "message")}
            if missing := [k for k, v in out.items() if not v]:
                raise invalid("actions", say('Send an Email: %s is required', missing[0]))
            for address in out["recipients"].split(","):
                found = re.search(r"<([^<>]*)>\s*$", address)
                address = (found[1] if found else address).strip()
                if address != "%{user}":
                    try:
                        validate_email(address)
                    except ValidationError:
                        raise invalid("actions", "Send an Email: not a valid recipient") from None
            sender = str(given.get("from") or "")
            if not sender.isdigit() or not Email.objects.filter(pk=sender).exists():
                raise invalid("actions", "Send an Email: select the sending address")
            return out | {"from": int(sender)}
        _, key, source = ACTIONS[kind]
        if not key:
            return []  # osTicket writes [] for an action with no settings
        value = given.get(key)
        if value not in [pk for pk, _ in source()]:
            raise invalid("actions", say("%s: not one of the choices", tr(ACTIONS[kind][0])))
        return {key: value}

    def save(self, obj, data: dict):
        values = self.values(obj) | data
        name = clean_name(values["name"], "Filter", 32)
        if Filter.objects.filter(name__iexact=name).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("name", "Name already in use")
        if not values["order"]:
            raise invalid("order", "Order required")
        target, email_id = values["target"], None
        if target.isdigit():
            if not Email.objects.filter(pk=target).exists():
                raise invalid("target", "Unknown or invalid target")
            target, email_id = "Email", int(target)
        elif target not in TARGETS:
            raise invalid("target", "Target required")
        rules = None
        if obj is None or "rules" in data:
            rules, fields = [], match_fields()
            for rule in values["rules"]:
                value = rule["value"].strip()
                if rule["field"] not in fields:
                    raise invalid("rules", "Invalid match selection")
                if rule["how"] in ("match", "not_match"):
                    value = pattern(value)
                if rule["field"] == "email" and rule["how"] == "equal":
                    try:
                        validate_email(value)
                    except ValidationError:
                        raise invalid("rules", "Valid email required for the match type") from None
                rules.append((rule["field"], rule["how"], value))
            if not rules:
                raise invalid("rules", "You must set at least one rule.")
        actions = None
        if "actions" in data:
            kinds = [a["type"] for a in values["actions"]]
            if any(k != "email" and kinds.count(k) > 1 for k in kinds):
                raise invalid("actions", "An action can be used once")
            actions = [(a["type"], self.settings_of(a["type"], a.get("settings") or {})) for a in values["actions"]]
        now = timezone.now()
        obj = obj or Filter(created=now, flags=0, status=0)
        obj.name, obj.execorder, obj.isactive = name, values["order"], int(values["is_active"])
        obj.stop_onmatch, obj.match_all_rules = int(values["stop_on_match"]), int(values["match_all"])
        obj.target, obj.email_id, obj.notes, obj.updated = target, email_id, self.note(values["notes"]), now
        obj.save()
        if rules is not None:
            FilterRule.objects.filter(filter=obj).delete()
            for what, how, value in rules:
                FilterRule.objects.create(filter=obj, what=what, how=how, val=value, isactive=1, notes="", created=now,
                                          updated=now)
        if actions is not None:
            FilterAction.objects.filter(filter=obj).delete()
            for position, (kind, config) in enumerate(actions, 1):
                FilterAction.objects.create(filter=obj, sort=position, type=kind, updated=now,
                                            configuration=json.dumps(config, separators=(",", ":")))
        return obj

    def set_enabled(self, pk: int, on: bool) -> None:
        f = self.find(pk)
        f.isactive, f.updated = int(on), timezone.now()
        f.save(update_fields=["isactive", "updated"])

    def delete(self, pk: int) -> None:
        f = self.find(pk)
        FilterRule.objects.filter(filter=f).delete()
        FilterAction.objects.filter(filter=f).delete()
        f.delete()


RESOURCES["ticket-filters"] = Filters()
