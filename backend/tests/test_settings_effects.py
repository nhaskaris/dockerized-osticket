"""Settings that change behaviour elsewhere: alerts on database errors, the daily update check, date formats and
external pictures."""

import json
import logging
import time
from datetime import UTC, datetime

import pytest
from django.db import DatabaseError

from api import admin_system, errorlog, exports, housekeeping, richtext
from api.i18n import formats
from api.mail import alerts, variables
from osticket.models import Config, Syslog

pytestmark = pytest.mark.django_db
WHEN = datetime(2026, 3, 5, 14, 7, tzinfo=UTC)


def setting(key, value):
    Config.objects.update_or_create(namespace="core", key=key, defaults={"value": value, "updated": WHEN})


def fail(exc):
    try:
        raise exc
    except type(exc):
        logging.getLogger("api.test").exception("the job failed")


def test_database_errors_reach_the_admin_once(monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "alert_admin", lambda subject, text: sent.append((subject, text)))
    errorlog._mailed.clear()
    fail(DatabaseError("table is gone"))
    fail(DatabaseError("table is gone"))
    fail(ValueError("not the database"))
    assert [subject for subject, _ in sent] == ["DB Error"]
    assert "table is gone" in sent[0][1]
    assert Syslog.objects.filter(title="DB Error").count() == 2


def test_database_errors_stay_silent_when_switched_off(monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "alert_admin", lambda *a: sent.append(a))
    errorlog._mailed.clear()
    setting("send_sql_errors", "0")
    fail(DatabaseError("table is gone"))
    assert sent == [] and Syslog.objects.filter(title="DB Error").count() == 1


def test_release_is_checked_twice_a_day_unless_off(monkeypatch):
    asked = []
    monkeypatch.setattr(admin_system, "_fetch", lambda url: (asked.append(url), ({"tag_name": "v9.0.0"}, ""))[1])
    housekeeping.run(["release"])
    housekeeping.run(["release"])
    assert len(asked) == 1
    setting("update_latest", json.dumps({"checked": time.time() - 50000}))
    setting("update_check", "no")
    housekeeping.run(["release"])
    assert len(asked) == 1
    setting("update_check", "yes")
    housekeeping.run(["release"])
    assert len(asked) == 2


def test_custom_and_24_hour_date_formats():
    assert exports.stamp(WHEN) == "2026-03-05 14:07"
    setting("date_formats", "custom")
    setting("datetime_format", "dd/MM/y h:mm a")
    setting("date_format", "d MMM y")
    setting("default_locale", "en_GB")
    assert exports.stamp(WHEN).lower() == "05/03/2026 2:07 pm"
    assert exports.stamp(WHEN, plain=True) == "2026-03-05 14:07"
    assert exports.stamp(WHEN, seconds=True) == "2026-03-05 14:07:00"
    assert exports.printed(WHEN).lower() == "05/03/2026 2:07 pm"
    assert formats.date(None, WHEN) == "5 Mar 2026"
    assert variables.date(WHEN, "en_GB").lower() == "05/03/2026 2:07 pm"
    setting("date_formats", "24")
    assert exports.printed(WHEN) == "3/5/26 14:07"
    assert variables.date(WHEN, "en_US").endswith("14:07")


def test_external_pictures_follow_the_setting():
    setting("helpdesk_url", "https://help.example.org/")
    html = ('<p>a<img src="https://track.example.com/p.png" alt="x>y"><img src="//track.example.com/p.png">'
            '<img src="/scp/file.php?key=1"><img src="https://help.example.org/logo.png"><img src="cid:abc"></p>')
    shown = richtext.show(html)
    assert "track.example.com" not in shown
    assert "/scp/file.php" in shown and "help.example.org/logo.png" in shown and "cid:abc" in shown
    assert "track.example.com" in richtext.clean(html)  # editing keeps them
    setting("allow_external_images", "1")
    assert richtext.show(html) == richtext.clean(html)
