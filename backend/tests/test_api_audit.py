import pytest
from django.db import connection
from rest_framework.test import APIClient

from osticket.models import Event
from tests.test_portal_open import topic  # noqa: F401
from tests.test_ported_plugins import install, w  # noqa: F401

TABLE = ("CREATE TABLE ost_audit (id integer PRIMARY KEY AUTOINCREMENT, object_type char(1), object_id int, event_id int,"
         " staff_id int, user_id int, data text, ip varchar(64), timestamp datetime)")


def table():
    for name in ("created", "edited", "deleted", "viewed", "assigned", "login", "logout"):
        Event.objects.get_or_create(name=name)
    with connection.cursor() as cursor:
        cursor.execute(TABLE if connection.vendor == "sqlite" else TABLE.replace("integer", "int").replace(
            "AUTOINCREMENT", "AUTO_INCREMENT"))


def add(letter, number, event, staff=0, user=0, data="[]", when="2026-03-05 10:00:00"):
    with connection.cursor() as cursor:
        cursor.execute("INSERT INTO ost_audit (object_type, object_id, event_id, staff_id, user_id, data, ip, timestamp)"
                       " SELECT %s, %s, id, %s, %s, %s, '10.0.0.1', %s FROM ost_event WHERE name = %s",
                       [letter, number, staff, user, data, when, event])


def sentence(row):
    return "".join(p["t"] for p in row["parts"])


@pytest.mark.django_db
def test_without_the_table_there_is_no_log(w):  # noqa: F811
    r = w["c"].get("/api/v1/audits")
    assert r.status_code == 404 and r.json()["type"].endswith("plugin")
    assert w["c"].get("/api/v1/me/shell").data["audit"] is False


@pytest.mark.django_db
def test_changes_views_and_sign_ins_are_recorded_and_listed(w):  # noqa: F811
    table()
    install(w["c"], "audit", {"sign_ins": True, "changes": True, "views": True})
    assert w["c"].get("/api/v1/me/shell").data["audit"] is True
    made = w["c"].post("/api/v1/teams", {"name": "Night shift"}, format="json")
    assert made.status_code == 201, made.data
    number = made.data["values"]["id"]
    assert w["c"].post("/api/v1/teams/bulk", {"ids": [number], "action": "delete"}, format="json").status_code == 200
    rows = w["c"].get("/api/v1/audits?type=E").data["rows"]
    assert [sentence(r).split(" ", 2)[0] for r in rows] == ["Agent", "Agent"]
    assert "deleted Team Night shift" in sentence(rows[0]) and "created Team Night shift" in sentence(rows[1])
    assert not any("href" in p for p in rows[0]["parts"])
    assert any(p.get("href") == f"#/admin/teams/{number}" for p in rows[1]["parts"])


@pytest.mark.django_db
def test_rows_written_by_the_php_plugin_are_read(w):  # noqa: F811
    table()
    ann = w["c"].get("/api/v1/me").data["id"]
    add("T", 7, "assigned", staff=ann, data='{"name": "100007", "person": "Ann Lee", "staff": "Bo Chen"}')
    add("T", 7, "viewed", user=3, data='{"name": "100007", "person": "Cy User"}', when="2026-04-01 09:00:00")
    add("D", 1, "edited", staff=ann, data='{"name": "=cmd", "person": "Ann Lee"}')
    log = w["c"].get("/api/v1/audits?type=T&order=ASC").data
    assert [sentence(r) for r in log["rows"]] == ["Agent Ann Lee assigned Ticket 100007 (Bo Chen)",
                                                  "User Cy User viewed Ticket 100007"]
    assert log["total"] == 2 and log["types"][0]["id"] == "" and log["states"][0]["id"] == "All"
    assert w["c"].get("/api/v1/audits?state=viewed").data["total"] == 1
    assert w["c"].get("/api/v1/audits?startDate=2026-04-01&endDate=2026-04-30").data["total"] == 1
    assert w["c"].get("/api/v1/audits?startDate=2026-05-01&endDate=2026-04-01").data["notice"]
    assert w["c"].get("/api/v1/audits?scope=ticket&id=7").data["total"] == 2
    assert w["c"].get(f"/api/v1/audits?scope=staff&id={ann}").data["total"] == 2
    assert w["c"].get("/api/v1/audits?scope=user&id=3").data["total"] == 1
    assert w["c"].get("/api/v1/audits?scope=other&id=3").status_code == 400
    out = w["c"].get("/api/v1/audits/export")
    text = b"".join(out.streaming_content).decode("utf-8-sig")
    assert text.splitlines()[0] == "Description,Timestamp,IP Address" and len(text.strip().splitlines()) == 4
    assert "audit-audits-" in out["Content-Disposition"]
    assert APIClient().get("/api/v1/audits").status_code in (401, 403)
