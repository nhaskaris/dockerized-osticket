import pytest

from osticket.models import Department, List, ListItem, ScheduleEntry, TicketStatus
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    support = f.dept("Support")
    boss = f.staff("boss", support, isadmin=True)
    return {"c": login(boss), "bob": f.staff("bob", support), "dept": support}


def post(w, path, data):
    return w["c"].post(f"/api/v1/{path}", data, format="json")


def patch(w, path, data):
    return w["c"].patch(f"/api/v1/{path}", data, format="json")


def made(w, path, data):
    r = post(w, path, data)
    assert r.status_code == 201, r.content
    return r.json()


def test_a_list_with_properties_items_and_import(w):
    out = made(w, "lists", {"name": "Rooms & halls", "fields": [{"label": "Floor", "name": "floor"}]})
    pk, floor = out["values"]["id"], out["fields"][0]["id"]
    assert out["values"]["name"] == "Rooms & halls" and List.objects.get().name == "Rooms &amp; halls"
    assert post(w, "lists", {"name": "rooms & halls"}).status_code == 422
    assert "fields.0.name" in patch(w, f"lists/{pk}", {"fields": [{"label": "x", "name": "a.b"}]}).json()["errors"]
    items = f"lists/{pk}/items"
    a = made(w, items, {"value": "B12", "properties": {"floor": "1"}})["values"]
    assert a["properties"] == {str(floor): "1"}
    assert post(w, items, {"value": "b12"}).status_code == 422
    r = post(w, f"{items}/import", {"csv": "value,abbreviation,floor\nA1,a,2\nB12,,3\n"})
    assert r.json() == {"imported": 2}
    rows = w["c"].get(f"/api/v1/{items}").json()["results"]
    assert [(x["value"], x["properties"][str(floor)]) for x in rows] == [("A1", "2"), ("B12", "3")]
    assert post(w, f"{items}/import", {"csv": "value,nope\nx,1"}).status_code == 422
    post(w, f"{items}/bulk", {"ids": [a["id"]], "action": "delete"})
    assert ListItem.objects.filter(list_id=pk).count() == 1
    assert post(w, "lists/bulk", {"ids": [pk], "action": "delete"}).json()["done"] == [pk] and not List.objects.exists()


def test_ticket_statuses_are_the_items_of_their_list(w):
    lst = List.objects.create(name="Ticket Status", sort_mode="SortCol", masks=13, type="ticket-status",
                              configuration="", created=f.NOW, updated=f.NOW)
    open_ = TicketStatus.objects.create(name="Open", state="open", mode=3, flags=0, sort=1, properties="{}",
                                        created=f.NOW, updated=f.NOW)
    items = f"lists/{lst.pk}/items"
    done = made(w, items, {"value": "Done", "state": "closed", "description": "d", "allow_reopen": True,
                           "reopen_status_id": open_.pk})["values"]
    assert done["allow_reopen"] and done["reopen_status_id"] == open_.pk
    assert "state" in patch(w, f"{items}/{open_.pk}", {"state": "closed"}).json()["errors"]
    r = post(w, f"{items}/bulk", {"ids": [open_.pk, done["id"]], "action": "delete"}).json()
    assert r["done"] == [done["id"]] and r["failed"][0]["id"] == open_.pk
    assert post(w, "lists/bulk", {"ids": [lst.pk], "action": "delete"}).json()["failed"]


def test_schedules_entries_clone_and_diagnostic(w):
    hdays = made(w, "schedules", {"name": "Holidays", "type": "hdays"})["values"]["id"]
    made(w, f"schedules/{hdays}/entries", {"name": "New year", "repeats": "yearly", "starts_on": "2026-01-01",
                                            "all_day": True})
    pk = made(w, "schedules", {"name": "Office", "type": "bizhrs", "timezone": "Europe/Athens",
                               "holidays": [hdays]})["values"]["id"]
    entries = f"schedules/{pk}/entries"
    week = made(w, entries, {"name": "Week", "repeats": "weekly", "weekly_day": "weekdays", "starts_on": "2026-01-01",
                             "starts_at": "09:00", "ends_at": "17:00"})["values"]
    assert week["weekly_day"] == "weekdays" and ScheduleEntry.objects.get(pk=week["id"]).repeats == "weekdays"
    assert "repeats" in post(w, entries, {"name": "Mon", "weekly_day": "1", "starts_on": "2026-01-01"}).json()["errors"]
    assert "ends_at" in patch(w, f"{entries}/{week['id']}", {"ends_at": "08:00"}).json()["errors"]
    # 31 December 2026 is a Thursday, 1 January a holiday: 3 hours from 15:00 end on Monday the 4th at 10:00
    r = w["c"].get(f"/api/v1/schedules/{pk}/diagnostic?date=2026-12-31T15:00&hours=3").json()
    assert r["due"].startswith("2027-01-04T10:00") and [t["hours"] for t in r["timeline"]] == [2.0, 1.0]
    copy = made(w, "schedules", {"name": "Copy", "type": "bizhrs", "clone_from": pk})["values"]["id"]
    assert ScheduleEntry.objects.filter(schedule_id=copy).count() == 1
    Department.objects.update(schedule=pk)
    assert post(w, "schedules/bulk", {"ids": [pk], "action": "delete"}).json()["done"] == [pk]
    assert not Department.objects.get().schedule_id and not ScheduleEntry.objects.filter(schedule_id=pk).exists()
