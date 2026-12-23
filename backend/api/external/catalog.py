"""Help topics, departments, teams, custom lists and ticket filters."""

import json

from django.db import transaction
from django.db.models import Count
from rest_framework.response import Response

from osticket.models import (
    Department,
    Filter,
    FilterAction,
    FilterRule,
    HelpTopic,
    List,
    ListItem,
    Team,
    TeamMember,
)

from ..admin_common import validated
from ..admin_filters import MATCH_TYPES, Filters, match_fields
from ..admin_lists import Items
from ..directory import invalid
from ..problems import Problem
from . import auth, payload


def _full(row, column: str, parent: str, seen: tuple = ()) -> str:
    above = getattr(row, parent)
    if above is None or above.pk in seen:
        return getattr(row, column)
    return f"{_full(above, column, parent, (*seen, row.pk))} / {getattr(row, column)}"


class Topics(auth.KeyView):
    def get(self, request):
        auth.require(request, "meta")
        return Response([{"id": t.pk, "name": _full(t, "topic", "topic_pid"), "pid": t.topic_pid_id or 0}
                         for t in HelpTopic.objects.filter(ispublic=1).order_by("topic")])


class Departments(auth.KeyView):
    def get(self, request):
        auth.require(request, "meta")
        return Response([{"id": d.pk, "name": d.name, "full_name": _full(d, "name", "pid"), "is_public": bool(d.ispublic)}
                         for d in Department.objects.order_by("name")])


class Teams(auth.KeyView):
    def get(self, request):
        auth.require(request, "meta")
        members = dict(TeamMember.objects.values_list("team_id").annotate(n=Count("pk")))
        return Response([{"id": t.pk, "name": t.name, "is_enabled": bool(t.flags & 1), "members_count": members.get(t.pk, 0)}
                         for t in Team.objects.order_by("name")])


class Lists(auth.KeyView):
    def get(self, request):
        auth.require(request, "meta")
        counts = dict(ListItem.objects.values_list("list_id").annotate(n=Count("pk")))
        return Response({"lists": [{"id": row.pk, "name": row.name, "name_plural": row.name_plural,
                                    "item_count": counts.get(row.pk, 0)} for row in List.objects.order_by("name")]})


class ListValues(auth.KeyView):
    """Adds values to a list; an entry may be a plain value or an object with `project_id` or `value` and properties."""

    def post(self, request, list_id: int):
        auth.require(request, "manage")
        data = payload.body(request, {"values", "update_existing"})
        values = data.get("values")
        if not isinstance(values, list) or len(values) > 5000:
            raise invalid("values", "values array required")
        items = Items(list_id)
        if items.statuses:
            raise Problem(403, "locked", "Items cannot be added to this list")
        inserted, skipped, errors = 0, 0, []
        for raw in values:
            entry = raw if isinstance(raw, dict) else {"value": raw}
            keyed = entry.get("project_id")
            value = str(keyed if keyed is not None else entry.get("value") or "").strip()
            sent = {k: v for k, v in entry.items() if k not in ("project_id", "value", "extra")}
            code = str(keyed if keyed is not None else entry.get("extra") or "") or None
            if not value or (code and ListItem.objects.filter(list_id=list_id, extra=code).exists()):
                skipped += 1
                continue
            existing = ListItem.objects.filter(list_id=list_id, value__iexact=value).first()
            if existing and not (data.get("update_existing") and sent):
                skipped += 1
                continue
            try:
                with transaction.atomic():
                    change = {"value": existing.value if existing else value, "properties": sent}
                    if code and not existing:
                        change["abbreviation"] = code
                    items.save(existing, change)
                inserted += 1
            except Problem as exc:
                skipped += 1
                errors.append(f"{value}: {exc.detail}")
        return Response({"list_id": list_id, "inserted": inserted, "skipped": skipped, "errors": errors}, status=201)


def _as_admin(data: dict, *, new: bool) -> dict:
    """PHP's field names to the ones the admin screen saves."""
    names = {"name": "name", "execorder": "order", "isactive": "is_active", "match_all_rules": "match_all",
             "stop_onmatch": "stop_on_match", "target": "target", "notes": "notes"}
    out = {names[k]: v for k, v in data.items() if k in names}
    if str(data.get("target")) == "Email" and data.get("email_id"):
        out["target"] = str(data["email_id"])
    if new:
        out = {"order": 99, "is_active": True, "match_all": False, "stop_on_match": False, "target": "Any", "notes": ""} | out
    try:
        if "rules" in data:
            out["rules"] = [{"field": r["what"], "how": r["how"], "value": str(r["val"])} for r in data["rules"]]
        if "actions" in data:
            out["actions"] = [{"type": a["type"], "settings": json.loads(c) if isinstance(c := a.get("configuration") or {}, str)
                               else c} for a in data["actions"]]
    except (KeyError, TypeError, ValueError):
        raise invalid("rules", "Invalid rules or actions") from None
    return out


class _FilterRequest:
    def __init__(self, data: dict):
        self.data = data


FILTER_FIELDS = {"name", "execorder", "isactive", "match_all_rules", "stop_onmatch", "target", "email_id", "notes",
                 "rules", "actions"}


def _save(request, existing: Filter | None) -> Filter:
    data = _as_admin(payload.body(request, FILTER_FIELDS), new=existing is None)
    with transaction.atomic():
        return Filters().save(existing, validated(Filters.Input, _FilterRequest(data)))


class FilterCollection(auth.KeyView):
    def get(self, request):
        auth.require(request, "manage")
        return Response({"filters": [
            {"id": f.pk, "name": f.name, "isactive": bool(f.isactive), "target": f.target, "notes": f.notes,
             "rules": [{"id": r.pk, "what": r.what, "how": r.how, "val": r.val}
                       for r in FilterRule.objects.filter(filter=f).order_by("pk")],
             "actions": [{"id": a.pk, "type": a.type, "configuration": a.configuration}
                         for a in FilterAction.objects.filter(filter=f).order_by("sort", "pk")]}
            for f in Filters().queryset().order_by("execorder", "pk")]})

    def post(self, request):
        auth.require(request, "manage")
        return Response({"id": _save(request, None).pk}, status=201)


class FilterItem(auth.KeyView):
    def put(self, request, pk: int):
        auth.require(request, "manage")
        _save(request, Filters().find(pk))
        return Response({"id": pk})

    def delete(self, request, pk: int):
        auth.require(request, "manage")
        with transaction.atomic():
            Filters().delete(pk)
        return Response(status=204)


class FilterFields(auth.KeyView):
    def get(self, request):
        auth.require(request, "manage")
        return Response({"fields": [{"key": k, "label": v} for k, v in match_fields().items()],
                         "how": list(MATCH_TYPES)})
