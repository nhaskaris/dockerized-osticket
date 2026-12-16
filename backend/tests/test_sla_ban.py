from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from api import sla
from osticket.models import Config, FilterRule, Schedule, ScheduleEntry, Sla, ThreadEntry
from tests import factories as f
from tests import test_api_ticket_more as more

pytestmark = pytest.mark.django_db
UTC = ZoneInfo("UTC")
login, url, w = more.login, more.url, more.w


def schedule(name="Office", flags=1, tz="UTC"):
    return Schedule.objects.create(flags=flags, name=name, timezone=tz, description="", created=f.NOW, updated=f.NOW)


def entry(sched, repeats, day=None, starts="08:00", ends="17:00", on="2019-01-07", week=None, month=None, name="e"):
    h, m = map(int, starts.split(":"))
    h2, m2 = map(int, ends.split(":"))
    return ScheduleEntry.objects.create(schedule=sched, flags=0, sort=0, name=name, repeats=repeats, starts_on=date.fromisoformat(on),
                                        starts_at=time(h, m), ends_on=date.fromisoformat(on), ends_at=time(h2, m2), stops_on=None,
                                        day=day, week=week, month=month, created=f.NOW, updated=f.NOW)


def office():
    s = schedule()
    for d in range(1, 6):
        entry(s, "weekly", day=d, on=f"2019-01-{6 + d:02d}")
    return s


def test_hours_skip_nights_and_weekends():
    s = office()
    friday_3pm = datetime(2026, 12, 18, 15, 0, tzinfo=UTC)
    # 2 hours left on Friday, then 4 hours of Monday morning
    assert sla.add_working_hours(s, friday_3pm, 6) == datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    assert sla.add_working_hours(s, datetime(2026, 12, 19, 10, 0, tzinfo=UTC), 1) == datetime(2026, 12, 21, 9, 0, tzinfo=UTC)  # a Saturday
    assert sla.add_working_hours(s, datetime(2026, 12, 16, 6, 0, tzinfo=UTC), 2) == datetime(2026, 12, 16, 10, 0, tzinfo=UTC)  # before opening


def test_holidays_and_time_zone():
    s = office()
    cal = schedule("Holidays", flags=0)
    entry(cal, "yearly", day=21, on="2019-12-21", month=12, starts="00:00", ends="23:59", name="Closed")
    Config.objects.create(namespace=f"schedule.{s.pk}", key="configuration", value=f'{{"holidays":[{cal.pk}]}}', updated=f.NOW)
    # Friday 2026-12-18 17:00 + 1h: Saturday and Sunday are off; Monday the 21st is a holiday -> Tuesday 9:00
    assert sla.add_working_hours(s, datetime(2026, 12, 18, 17, 0, tzinfo=UTC), 1) == datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    athens = schedule("Athens", tz="Europe/Athens")
    entry(athens, "daily", starts="09:00", ends="17:00", on="2019-01-01")
    # 06:00 UTC is 08:00 in Athens in winter: one hour waits until 09:00 local = 07:00 UTC, so 10:00 local = 08:00 UTC
    assert sla.add_working_hours(athens, datetime(2026, 12, 16, 6, 0, tzinfo=UTC), 1) == datetime(2026, 12, 16, 8, 0, tzinfo=UTC)


def test_monthly_and_yearly_rules():
    s = schedule()
    m = entry(s, "monthly", day=1, week=-1, on="2019-01-01", month=None)  # last Monday of the month
    assert sla.occurs(m, date(2026, 12, 28)) and not sla.occurs(m, date(2026, 12, 21))
    y = entry(s, "yearly", day=25, on="2019-12-25", month=12)
    assert sla.occurs(y, date(2027, 12, 25)) and not sla.occurs(y, date(2027, 12, 24))
    nth = entry(s, "yearly", day=4, week=4, on="2019-11-28", month=11)  # Thanksgiving: 4th Thursday of November
    assert sla.occurs(nth, date(2026, 11, 26))


def test_ticket_due_date_uses_schedule_then_plain_hours(w):
    plan = Sla.objects.create(schedule=None, flags=1, grace_period=4, name="Gold", created=f.NOW, updated=f.NOW)
    t = w["t1"]
    t.sla, t.created = plan, datetime(2026, 12, 18, 15, 0, tzinfo=UTC)
    assert sla.due_date(t) == datetime(2026, 12, 18, 19, 0, tzinfo=UTC)  # no schedule anywhere: plain hours
    Config.objects.create(namespace="core", key="schedule_id", value=str(office().pk), updated=f.NOW)
    assert sla.due_date(t) == datetime(2026, 12, 21, 10, 0, tzinfo=UTC)  # the help desk's default schedule
    own = schedule("Plan hours")
    entry(own, "daily", starts="00:00", ends="23:59", on="2019-01-01")
    plan.schedule = own
    assert sla.due_date(t) == datetime(2026, 12, 18, 19, 0, tzinfo=UTC)  # the plan's own schedule beats the default
    t.dept.schedule = office()
    assert sla.due_date(t) == datetime(2026, 12, 21, 10, 0, tzinfo=UTC)  # the department's schedule wins
    plan.flags = 0
    assert sla.due_date(t) is None  # an inactive plan gives no date


def test_editing_the_sla_recomputes_est_duedate(w):
    f.priority("High")
    Config.objects.create(namespace="core", key="schedule_id", value=str(office().pk), updated=f.NOW)
    plan = Sla.objects.create(schedule=None, flags=1, grace_period=1, name="Quick", created=f.NOW, updated=f.NOW)
    r = login(w["ann"]).patch(url(w["t1"], "/fields/sla"), {"value": plan.pk}, format="json")
    assert r.status_code == 200, r.content
    w["t1"].refresh_from_db()
    assert w["t1"].est_duedate is not None and w["t1"].est_duedate > w["t1"].created


def test_ban_unban_and_reply_check(w):
    w["ann"].permissions = '{"emails.banlist": 1}'
    w["ann"].save()
    c = login(w["ann"])
    assert c.get(url(w["t1"])).json()["banned"] is False
    assert c.put(url(w["t1"], "/ban")).json() == {"banned": True}
    assert c.put(url(w["t1"], "/ban")).status_code == 409
    rule = FilterRule.objects.get(val="karen@example.org")
    assert rule.what == "email" and rule.how == "equal" and rule.filter.name == "SYSTEM BAN LIST" and rule.isactive == 1
    assert c.get(url(w["t1"])).json()["banned"] is True
    r = c.post(url(w["t1"], "/entries"), {"type": "response", "body": "Hello there, how are you?"}, format="json")
    assert r.status_code == 422 and "banlist" in r.json()["detail"] and not ThreadEntry.objects.filter(type="R").exists()
    assert c.post(url(w["t1"], "/entries"), {"type": "note", "body": "internal"}, format="json").status_code == 201  # notes are fine
    assert c.delete(url(w["t1"], "/ban")).json() == {"banned": False}
    assert c.delete(url(w["t1"], "/ban")).status_code == 409
    assert c.post(url(w["t1"], "/entries"), {"type": "response", "body": "Hello there, how are you?"}, format="json").status_code == 201


def test_ban_needs_the_permission(w):
    assert login(w["ann"]).put(url(w["t1"], "/ban")).status_code == 403
