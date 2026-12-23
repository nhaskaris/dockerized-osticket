import pytest

from osticket.models import Config, Content, Form, FormField, HelpTopic, List, ListItem, Sequence, Translation
from tests import factories as f
from tests.test_api_ticket_more import role
from tests.test_mail import client
from tests.test_portal_account import config

GREEK = {"HTTP_ACCEPT_LANGUAGE": "el"}


@pytest.fixture(autouse=True)
def greek_pack(settings, tmp_path):
    (tmp_path / "el" / "email").mkdir(parents=True)
    settings.OST_LOCALE_DIR = str(tmp_path)


def admin(db):
    return f.staff("boss", f.dept("IT"), isadmin=1)


def test_number_sequences(db):
    api = client(admin(db))
    made = api.post("/api/v1/sequences", {"name": "HUA", "next": 41, "padding": "0"}, format="json")
    assert made.status_code == 201, made.content
    pk = made.json()["values"]["id"]
    assert api.post("/api/v1/sequences", {"name": "hua"}, format="json").status_code == 422
    assert api.post("/api/v1/sequences", {"name": "x", "next": 0}, format="json").status_code in (400, 422)
    assert api.patch(f"/api/v1/sequences/{pk}", {"next": 100}, format="json").json()["values"]["next"] == 100
    config(ticket_sequence_id=str(pk))
    bulk = api.post("/api/v1/sequences/bulk", {"action": "delete", "ids": [pk]}, format="json").json()
    assert bulk["done"] == [] and "in use" in bulk["failed"][0]["detail"]
    Config.objects.filter(key="ticket_sequence_id").delete()
    Sequence.objects.filter(pk=pk).update(flags=1)
    assert api.post("/api/v1/sequences/bulk", {"action": "delete", "ids": [pk]}, format="json").json()["done"] == []
    Sequence.objects.filter(pk=pk).update(flags=0)
    assert api.post("/api/v1/sequences/bulk", {"action": "delete", "ids": [pk]}, format="json").json()["done"] == [pk]


def test_topic_translation_is_stored_and_shown(db):
    config(secondary_langs="el", system_language="en_US")
    api = client(admin(db))
    topic = HelpTopic.objects.create(topic="Printing", flags=2, ispublic=1, not_selectable=0, sort=1, noautoresp=0,
                                     sequence_id=None, number_format="", notes="", created=f.NOW, updated=f.NOW)
    url = f"/api/v1/content-translations/help-topic/{topic.pk}"
    shown = api.get(url).json()
    assert shown["languages"] == ["el"] and shown["items"][0]["source"] == "Printing"
    key = shown["items"][0]["key"]
    assert api.put(url, {"values": {key: {"fr": "x"}}}, format="json").status_code == 422
    assert api.put(url, {"values": {"topic.name.999999": {"el": "x"}}}, format="json").status_code == 422
    done = api.put(url, {"values": {key: {"el": "<b>Εκτυπώσεις</b>"}}}, format="json")
    assert done.json()["items"][0]["values"]["el"] == "Εκτυπώσεις"

    def names(**headers):
        rows = client(f.staff(f"a{len(headers)}", f.dept(f"D{len(headers)}"), role=role({"ticket.create": 1}))).get(
            "/api/v1/tickets/create-options", **headers).json()["topics"]
        return {row["name"] for row in rows if row["id"] == topic.pk}

    assert names(**GREEK) == {"Εκτυπώσεις"}
    assert names() == {"Printing"}
    public = client(f.staff("p", f.dept("P"))).get("/api/v1/portal/tickets/create-options", **GREEK)
    assert {t["name"] for t in public.json()["topics"]} == {"Εκτυπώσεις"}
    api.put(url, {"values": {key: {"el": ""}}}, format="json")
    assert not Translation.objects.filter(type="phrase").exists()


def test_form_list_and_page_translations(db):
    config(secondary_langs="el", system_language="en_US")
    api = client(admin(db))
    items = List.objects.create(name="Building", name_plural="Buildings", sort_mode="SortCol", masks=0, type="",
                                configuration="", notes="", created=f.NOW, updated=f.NOW)
    item = ListItem.objects.create(list=items, status=1, value="Library", extra="", sort=1, properties="")
    form = Form.objects.create(type="G", flags=1, title="Where", instructions="Tell us", name="", notes="",
                               created=f.NOW, updated=f.NOW)
    field = FormField.objects.create(form=form, flags=1, type=f"list-{items.pk}", label="Building", name="b", hint="Pick",
                                     configuration="", sort=1, created=f.NOW, updated=f.NOW)
    url = f"/api/v1/content-translations/form/{form.pk}"
    keys = [row["key"] for row in api.get(url).json()["items"]]
    assert keys == [f"form.title.{form.pk}", f"form.instructions.{form.pk}", f"field.label.{field.pk}",
                    f"field.hint.{field.pk}"]
    api.put(url, {"values": {keys[0]: {"el": "Πού"}, keys[2]: {"el": "Κτίριο"}}}, format="json")
    api.put(f"/api/v1/content-translations/list/{items.pk}",
            {"values": {f"listitem.value.{item.pk}": {"el": "Βιβλιοθήκη"}}}, format="json")
    assert Translation.objects.filter(type="phrase").count() == 3

    page = Content.objects.create(type="other", name="Rules", body="<p>Be kind</p>", isactive=1, notes="",
                                  created=f.NOW, updated=f.NOW)
    done = api.put(f"/api/v1/content-translations/page/{page.pk}",
                   {"values": {f"page.name.{page.pk}": {"el": "Κανόνες"}, f"page.body.{page.pk}": {"el": "<p>Ευγένεια</p>"}}},
                   format="json")
    assert done.status_code == 200, done.content
    read = client(f.staff("q", f.dept("Q"))).get("/api/v1/portal/pages/rules", **GREEK).json()
    assert read["name"] == "Κανόνες" and "Ευγένεια" in read["html"]
