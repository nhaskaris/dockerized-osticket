"""Business hour and holiday schedules with their entries, and the diagnostic that counts working hours from a moment
(class.schedule.php). Entry times are in the schedule's time zone."""

import json
import zoneinfo
from datetime import UTC, date, datetime, time

from django.db import transaction
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers, status
from rest_framework.response import Response

from osticket.models import Config, Department, Schedule, ScheduleEntry, Sla

from . import sla
from .admin_common import AdminView, BulkInput, clean_name, validated
from .admin_manage import RESOURCES, Resource, choices
from .directory import invalid
from .i18n.current import say, tr
from .problems import Problem

BIZHRS = sla.BIZHRS
TYPES = {"bizhrs": "Business Hours", "hdays": "Holidays"}
REPEATS = {"never": "Once", "daily": "Daily", "weekly": "Weekly", "monthly": "Monthly", "yearly": "Yearly"}
DAYS = {1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday", 7: "Sunday"}
WEEKS = {1: "First", 2: "Second", 3: "Third", 4: "Fourth", 5: "Fifth", -1: "Last"}
MONTHS = dict(enumerate(("January", "February", "March", "April", "May", "June", "July", "August", "September",
                         "October", "November", "December"), start=1))
RANGES = {"weekdays": "Weekdays (Mon-Fri)", "weekends": "Weekends (Sat-Sun)"}


def kind_of(schedule) -> str:
    return "bizhrs" if schedule.flags & BIZHRS else "hdays"


def holiday_ids(schedule) -> list[int]:
    return [h.pk for h in sla.holidays_of(schedule)]


class Schedules(Resource):
    model = Schedule
    unknown = "Unknown or invalid schedule"
    actions = ("delete",)

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=255)
        type = serializers.ChoiceField(required=False, choices=list(TYPES))
        timezone = serializers.CharField(required=False, allow_blank=True, max_length=64)
        description = serializers.CharField(required=False, allow_blank=True, max_length=255)
        holidays = serializers.ListField(required=False, child=serializers.IntegerField(), max_length=100)
        clone_from = serializers.IntegerField(required=False)

    def rows(self) -> list[dict]:
        return [{"id": s.pk, "name": s.name, "type": TYPES[kind_of(s)],
                 "entries": ScheduleEntry.objects.filter(schedule=s).count(), "created": s.created,
                 "updated": s.updated} for s in Schedule.objects.order_by("name")]

    def values(self, s) -> dict:
        if s is None:
            return {"name": "", "type": "bizhrs", "timezone": "", "description": "", "holidays": []}
        return {"name": s.name, "type": kind_of(s), "timezone": s.timezone or "", "description": s.description or "",
                "holidays": holiday_ids(s)}

    def options(self) -> dict:
        holidays = [s for s in Schedule.objects.order_by("name") if not s.flags & BIZHRS]
        return {"type": choices(TYPES.items()), "timezone": choices((z, z) for z in sorted(zoneinfo.available_timezones())),
                "holidays": choices((s.pk, s.name) for s in holidays)}

    def details(self, s) -> dict:
        if s is None:
            return {}
        entries = ScheduleEntry.objects.filter(schedule=s).order_by("sort", "name", "pk")
        return {"entries": [{"id": e.pk, "name": e.name, "when": describe(e), "updated": e.updated} for e in entries]}

    def save(self, obj, data: dict):
        source = None
        if obj is None and data.get("clone_from"):
            source = self.find(data["clone_from"])
        values = self.values(obj) | data
        name = clean_name(values["name"], "Schedule", 255)
        if Schedule.objects.filter(name__iexact=name).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("name", "Name already in use")
        zone = values["timezone"]
        if zone and zone not in zoneinfo.available_timezones():
            raise invalid("timezone", "Selection required")
        if obj and data.get("type") not in (None, kind_of(obj)):
            raise invalid("type", "The type of a schedule cannot change")
        if source and kind_of(source) != values["type"]:
            raise invalid("type", say('Type must be %s to clone this schedule', TYPES[kind_of(source)]))
        now = timezone.now()
        obj = obj or Schedule(created=now, flags=BIZHRS if values["type"] == "bizhrs" else 0)
        obj.name, obj.timezone, obj.updated = name, zone or None, now
        obj.description = strip_tags(values["description"]).strip()
        obj.save()
        if obj.flags & BIZHRS and ("holidays" in data or source is None and obj.created == now):
            wanted = set(values["holidays"])
            if wanted - {s["id"] for s in self.options()["holidays"]}:
                raise invalid("holidays", "Unknown holiday schedule")
            save_holidays(obj, sorted(wanted), now)
        if source:
            for entry in ScheduleEntry.objects.filter(schedule=source).order_by("pk"):
                entry.pk, entry.schedule, entry.created, entry.updated = None, obj, now, now
                entry.save()
        return obj

    def delete(self, pk: int) -> None:
        s = self.find(pk)
        ScheduleEntry.objects.filter(schedule=s).delete()
        Config.objects.filter(namespace=f"schedule.{s.pk}").delete()
        Config.objects.filter(namespace="core", key="schedule_id", value=str(s.pk)).update(value="0")
        Department.objects.filter(schedule_id=s.pk).update(schedule=None)
        Sla.objects.filter(schedule_id=s.pk).update(schedule=None)
        s.delete()


def save_holidays(schedule, ids: list[int], now) -> None:
    namespace = f"schedule.{schedule.pk}"
    value = json.dumps({"holidays": ids})
    if not Config.objects.filter(namespace=namespace, key="configuration").update(value=value, updated=now):
        Config.objects.create(namespace=namespace, key="configuration", value=value, updated=now)


RESOURCES["schedules"] = Schedules()


# ---- entries -------------------------------------------------------------------------------------------------

class EntryInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=255)
    repeats = serializers.ChoiceField(required=False, choices=list(REPEATS))
    starts_on = serializers.DateField(required=False)
    all_day = serializers.BooleanField(required=False)
    starts_at = serializers.TimeField(required=False)
    ends_at = serializers.TimeField(required=False)
    stops_on = serializers.DateField(required=False, allow_null=True)
    weekly_day = serializers.ChoiceField(required=False, allow_blank=True, choices=["", *map(str, DAYS), *RANGES])
    monthly = serializers.ChoiceField(required=False, choices=["day", *map(str, WEEKS)])
    monthly_day = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=7)
    yearly = serializers.ChoiceField(required=False, choices=["date", *map(str, WEEKS)])
    yearly_day = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=7)
    yearly_month = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=12)


def full_day(entry) -> bool:
    return entry.starts_at == time(0, 0) and entry.ends_at >= time(23, 59)


def describe(e) -> str:
    text, when = REPEATS.get(e.repeats, RANGES.get(e.repeats, e.repeats)), ""
    if e.repeats == "weekly":
        when = DAYS.get(e.day, "")
    elif e.repeats == "monthly":
        when = f"the {WEEKS.get(e.week, '')} {DAYS.get(e.day, '')}" if e.week else f"day {e.day} of the month"
    elif e.repeats == "yearly":
        month = MONTHS.get(e.month, "")
        when = f"the {WEEKS.get(e.week, '')} {DAYS.get(e.day, '')} in {month}" if e.week else f"{month} {e.day}"
    elif e.repeats == "never" and e.starts_on:
        when = e.starts_on.isoformat()
    if when:
        text += f" on {when}"
    if e.starts_at and e.ends_at and not full_day(e):
        text += f" ({e.starts_at:%H:%M} - {e.ends_at:%H:%M})"
    return text


def entry_values(schedule, e) -> dict:
    hours = bool(schedule.flags & BIZHRS)
    out = {"name": "", "repeats": "weekly", "starts_on": date.today(), "all_day": not hours,
           "starts_at": time(8 if hours else 0, 0), "ends_at": time(17, 0) if hours else time(23, 59), "stops_on": None,
           "weekly_day": "", "monthly": "day", "monthly_day": None, "yearly": "date", "yearly_day": None,
           "yearly_month": None}
    if e is None:
        return out
    out |= {"name": e.name, "repeats": e.repeats, "starts_on": e.starts_on, "all_day": full_day(e),
            "starts_at": e.starts_at, "ends_at": e.ends_at, "stops_on": e.stops_on.date() if e.stops_on else None}
    if e.repeats == "weekly":
        out["weekly_day"] = str(e.day)
    elif e.repeats in RANGES:
        out |= {"repeats": "weekly", "weekly_day": e.repeats}
    elif e.repeats == "monthly":
        out |= {"monthly": str(e.week) if e.week else "day", "monthly_day": e.day}
    elif e.repeats == "yearly":
        out |= {"yearly": str(e.week) if e.week else "date", "yearly_day": e.day, "yearly_month": e.month}
    return out


def columns(v: dict) -> dict:
    """The form's answers as the schedule_entry columns (ScheduleEntryForm::process)."""
    repeats, starts_on = v["repeats"], v["starts_on"]
    day = week = month = None
    stops = v["stops_on"] if repeats != "never" else None
    if stops and stops <= starts_on:
        raise invalid("stops_on", "Must be after the start date")
    starts_at, ends_at = (time(0, 0), time(23, 59, 59)) if v["all_day"] else (v["starts_at"], v["ends_at"])
    if not v["all_day"]:
        starts_at, ends_at = starts_at.replace(second=0), ends_at.replace(second=59 if ends_at.minute else 0)
        if starts_at >= ends_at:
            raise invalid("ends_at", "Invalid time span")
    if repeats == "weekly":
        if v["weekly_day"] in RANGES:
            repeats = v["weekly_day"]
        elif v["weekly_day"]:
            day = int(v["weekly_day"])
        else:
            raise invalid("weekly_day", "Selection required")
    elif repeats == "monthly":
        if v["monthly"] == "day":
            day = starts_on.day
        elif v["monthly_day"]:
            week, day = int(v["monthly"]), v["monthly_day"]
        else:
            raise invalid("monthly_day", "Selection required")
    elif repeats == "yearly":
        if v["yearly"] == "date":
            day, month = starts_on.day, starts_on.month
        else:
            for name in ("yearly_day", "yearly_month"):
                if not v[name]:
                    raise invalid(name, "Selection required")
            week, day, month = int(v["yearly"]), v["yearly_day"], v["yearly_month"]
    return {"repeats": repeats, "starts_on": starts_on, "starts_at": starts_at, "ends_on": starts_on,
            "ends_at": ends_at, "stops_on": datetime.combine(stops, time(), UTC) if stops else None, "day": day,
            "week": week, "month": month}


def check_unique(schedule, entry, row: dict) -> None:
    """Entries of a schedule may not say the same thing twice."""
    others = ScheduleEntry.objects.filter(schedule=schedule).exclude(pk=entry.pk if entry else None)
    repeats, day = row["repeats"], row["day"]
    error = None
    if repeats == "weekly" and others.filter(repeats="weekdays" if day <= 5 else "weekends").exists():
        error = "Weekdays entry already exists" if day <= 5 else "Weekends entry already exists"
    elif repeats == "weekdays" and others.filter(repeats="weekly", day__lte=5).exists():
        error = "Week day entry already exists"
    elif repeats == "weekends" and others.filter(repeats="weekly", day__gt=5).exists():
        error = "Weekend day entry already exists"
    elif repeats == "daily" and entry is None and others.exists():
        error = "Other entries already exist"
    elif repeats != "daily" and others.filter(repeats="daily").exists():
        error = "Daily entry already exists"
    else:
        same = {"repeats": repeats, "day": day, "week": row["week"], "month": row["month"]}
        if repeats == "never":
            same["starts_on"] = row["starts_on"]
        if others.filter(**same).exists():
            error = "Entry matching the selection already exists"
    if error:
        raise invalid("repeats", error)


def save_entry(schedule, entry, data: dict):
    values = entry_values(schedule, entry) | data
    name = clean_name(values["name"], "Entry", 255)
    if ScheduleEntry.objects.filter(schedule=schedule, name__iexact=name).exclude(pk=entry.pk if entry else None).exists():
        raise invalid("name", "Name must be unique")
    row = columns(values)
    check_unique(schedule, entry, row)
    now = timezone.now()
    entry = entry or ScheduleEntry(schedule=schedule, flags=0, sort=0, created=now)
    for key, value in row.items():
        setattr(entry, key, value)
    entry.name, entry.updated = name, now
    entry.save()
    return entry


def entry_payload(schedule, entry) -> dict:
    values = entry_values(schedule, entry)
    if entry is not None:
        values = {"id": entry.pk, **values}
    options = {"repeats": choices(REPEATS.items()),
               "weekly_day": choices([(str(k), v) for k, v in DAYS.items()] + list(RANGES.items())),
               "monthly": choices([("day", "Day of the Month Entered")] + [(str(k), v) for k, v in WEEKS.items()]),
               "yearly": choices([("date", "Date Entered")] + [(str(k), v) for k, v in WEEKS.items()]),
               "monthly_day": choices(DAYS.items()), "yearly_day": choices(DAYS.items()),
               "yearly_month": choices(MONTHS.items())}
    return {"values": values, "options": options, "timezone": schedule.timezone or ""}


def find_entry(pk: int, entry_id: int):
    schedule = RESOURCES["schedules"].find(pk)
    entry = ScheduleEntry.objects.filter(pk=entry_id, schedule=schedule).first()
    if entry is None:
        raise Problem(404, "not-found", "Unknown entry")
    return schedule, entry


class Entries(AdminView):
    def post(self, request, pk: int):
        schedule = RESOURCES["schedules"].find(pk)
        data = validated(EntryInput, request)
        with transaction.atomic():
            entry = save_entry(schedule, None, data)
        return Response(entry_payload(*find_entry(pk, entry.pk)), status=status.HTTP_201_CREATED)


class EntryForm(AdminView):
    def get(self, request, pk: int):
        return Response(entry_payload(RESOURCES["schedules"].find(pk), None))


class EntryDetail(AdminView):
    def get(self, request, pk: int, entry_id: int):
        return Response(entry_payload(*find_entry(pk, entry_id)))

    def patch(self, request, pk: int, entry_id: int):
        schedule, entry = find_entry(pk, entry_id)
        data = validated(EntryInput, request)
        with transaction.atomic():
            save_entry(schedule, entry, data)
        return Response(entry_payload(*find_entry(pk, entry_id)))


class EntryBulk(BulkInput):
    action = serializers.ChoiceField(choices=("delete",))


class EntriesBulk(AdminView):
    def post(self, request, pk: int):
        schedule = RESOURCES["schedules"].find(pk)
        ids = validated(EntryBulk, request)["ids"]
        done = list(ScheduleEntry.objects.filter(schedule=schedule, pk__in=ids).values_list("pk", flat=True))
        ScheduleEntry.objects.filter(pk__in=done).delete()
        return Response({"done": done, "failed": [{"id": i, "detail": tr("Unknown entry")} for i in ids if i not in done]})


class DiagnosticInput(serializers.Serializer):
    date = serializers.DateTimeField(default_timezone=UTC)
    hours = serializers.FloatField(min_value=0, max_value=10000)


class Diagnostic(AdminView):
    """The working hours counted from a moment, day by day."""

    def get(self, request, pk: int):
        schedule = RESOURCES["schedules"].find(pk)
        if not schedule.flags & BIZHRS:
            raise Problem(404, "not-found", "Only business hours can be diagnosed")
        data = DiagnosticInput(data=request.query_params)
        data.is_valid(raise_exception=True)
        # the moment typed is one of the schedule's own time zone
        start = data.validated_data["date"].replace(tzinfo=sla._zone(schedule))
        timeline: list[dict] = []
        due = sla.add_working_hours(schedule, start, data.validated_data["hours"], timeline)
        if due is None:
            raise Problem(422, "no-result", "The schedule has no working time for that")
        return Response({"start": start, "due": due.astimezone(start.tzinfo), "timeline": timeline,
                         "timezone": str(start.tzinfo)})
