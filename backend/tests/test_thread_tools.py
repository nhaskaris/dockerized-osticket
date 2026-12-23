import pytest

from osticket.models import Draft, Event, ThreadEntry, ThreadReferral, Ticket
from tests import factories as f
from tests.test_api_ticket_actions import ALL, events, login, role, url, world  # noqa: F401 - world is a fixture

pytestmark = pytest.mark.django_db


@pytest.fixture
def desk(world):  # noqa: F811
    for name in ("referred", "resent", "transferred"):
        Event.objects.get_or_create(name=name)
    referrer = role(ALL | {"ticket.refer": 1, "ticket.transfer": 1, "ticket.delete": 1, "thread.edit": 1})
    world["lead"] = f.staff("lead", world["dept"], role=referrer)
    other = f.dept("Sales")
    world["other"] = other
    world["carl"] = f.staff("carl", other, role=referrer)
    return world


def test_refer_to_an_agent_and_remove_it(desk):
    c = login(desk["lead"])
    path = url(desk["t"], "/referrals")
    targets = c.get(path).json()["targets"]
    assert [a["id"] for a in targets["staff"]] == [desk["carl"].pk] and desk["other"].pk in [d["id"] for d in targets["department"]]
    assert login(desk["carl"]).get(url(desk["t"])).status_code == 404
    r = c.post(path, {"type": "staff", "id": desk["carl"].pk, "comments": "Please have a look"}, format="json")
    assert r.status_code == 201, r.content
    assert events(desk["thread"])[0][0] == "referred"
    assert ThreadEntry.objects.filter(thread=desk["thread"], type="N", title="Referral").exists()
    assert login(desk["carl"]).get(url(desk["t"])).status_code == 200
    assert c.post(path, {"type": "staff", "id": desk["carl"].pk}, format="json").status_code == 422
    row = r.json()["results"][0]
    assert c.delete(f"{path}/{row['id']}").status_code == 204 and not ThreadReferral.objects.exists()


def test_the_ticket_says_what_may_be_changed(desk):
    d = login(desk["ann"]).get(url(desk["t"])).json()
    assert d["can"]["refer"] is False and d["thread"]["entries"][0]["editable"] is False
    assert login(desk["lead"]).get(url(desk["t"])).json()["can"]["refer"] is True


def test_referring_needs_the_permission(desk):
    assert login(desk["ann"]).get(url(desk["t"], "/referrals")).status_code == 403


def test_an_edit_keeps_the_old_text_as_history(desk):
    ann = login(desk["ann"])
    first = ann.post(url(desk["t"], "/entries"), {"type": "note", "body": "Firts version", "title": "Note"}, format="json").json()["entry"]
    path = url(desk["t"], f"/entries/{first['id']}")
    assert ann.get(path).json()["body"] == "Firts version"
    assert login(desk["bob"]).get(path).status_code == 403
    second = ann.put(path, {"body": "First version", "title": "Note"}, format="json").json()["entry"]
    assert second["edited"] and second["id"] != first["id"]
    shown = [e["id"] for e in ann.get(url(desk["t"])).json()["thread"]["entries"]]
    assert second["id"] in shown and first["id"] not in shown
    third = login(desk["lead"]).put(url(desk["t"], f"/entries/{second['id']}"), {"body": "Third"}, format="json").json()["entry"]
    history = ann.get(url(desk["t"], f"/entries/{third['id']}")).json()["history"]
    assert [h["body"] for h in history] == ["First version", "Firts version"]
    assert ann.get(path).status_code == 404


def test_resending_marks_the_entry(desk):
    ann = login(desk["ann"])
    reply = ann.post(url(desk["t"], "/entries"), {"type": "response", "body": "Restart the printer please"}, format="json").json()["entry"]
    r = ann.put(url(desk["t"], f"/entries/{reply['id']}"), {"body": "Restart the scanner please", "resend": True}, format="json")
    assert r.status_code == 200, r.content
    assert ThreadEntry.objects.get(pk=r.json()["entry"]["id"]).flags & 0x18 == 0x18
    assert events(desk["thread"])[-1][0] == "resent"


def test_a_draft_is_kept_until_the_reply_is_posted(desk):
    ann = login(desk["ann"])
    path = url(desk["t"], "/drafts/response")
    for text in ("Half a", "Half a sentence here"):
        assert ann.put(path, {"body": text}, format="json").status_code == 204
    assert Draft.objects.count() == 1 and ann.get(path).json() == {"body": "Half a sentence here"}
    assert login(desk["bob"]).get(path).json() == {"body": ""}
    ann.post(url(desk["t"], "/entries"), {"type": "response", "body": "Half a sentence here"}, format="json")
    assert not Draft.objects.exists()


def test_bulk_transfer_and_delete(desk):
    c = login(desk["lead"])
    r = c.post("/api/v1/tickets/bulk", {"ids": [desk["t"].pk], "department": desk["other"].pk, "refer": True}, format="json")
    assert r.json() == {"done": 1, "failed": []}
    assert Ticket.objects.get(pk=desk["t"].pk).dept_id == desk["other"].pk
    denied = login(desk["ann"]).post("/api/v1/tickets/bulk", {"ids": [desk["t"].pk], "delete": True}, format="json").json()
    assert denied["done"] == 0 and len(denied["failed"]) == 1
    carl = login(desk["carl"])
    assert carl.post("/api/v1/tickets/bulk", {"ids": [desk["t"].pk], "delete": True}, format="json").json()["done"] == 1
    assert not Ticket.objects.filter(pk=desk["t"].pk).exists()
