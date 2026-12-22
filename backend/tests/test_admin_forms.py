import json

import pytest

from osticket.models import Form, FormEntry, FormEntryValue, FormField
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    support = f.dept("Support")
    return {"c": login(f.staff("boss", support, isadmin=True))}


def made(w, data):
    r = w["c"].post("/api/v1/forms", data, format="json")
    assert r.status_code == 201, r.content
    return r.json()


def patch(w, pk, data):
    return w["c"].patch(f"/api/v1/forms/{pk}", data, format="json")


def put(w, form, field, data):
    return w["c"].put(f"/api/v1/forms/{form}/fields/{field}/configuration", data, format="json")


def test_a_custom_form_and_its_fields(w):
    out = made(w, {"title": "Hardware", "fields": [{"label": "Serial", "name": "serial", "mode": "f"},
                                                   {"label": "Extra", "type": "memo"}]})
    pk = out["values"]["id"]
    serial, extra = out["fields"]
    assert serial["required"] and FormField.objects.get(pk=serial["id"]).flags == 0x7001
    assert "fields.0.name" in patch(w, pk, {"fields": [{"label": "x", "name": "1x"}]}).json()["errors"]
    assert "fields.0.type" in patch(w, pk, {"fields": [{"id": extra["id"], "type": "nope"}]}).json()["errors"]
    entry = FormEntry.objects.create(form_id=pk, object_id=1, object_type="T", sort=1, created=f.NOW, updated=f.NOW)
    FormEntryValue.objects.create(entry=entry, field_id=serial["id"], value="abc", value_id=None)
    r = patch(w, pk, {"fields": [{"id": serial["id"], "delete": True}, {"id": extra["id"], "delete": True}]})
    assert r.status_code == 200 and not r.json()["fields"]
    assert list(FormField.objects.values_list("pk", "form_id")) == [(serial["id"], 0)] or \
        list(FormField.objects.values_list("pk", "form_id")) == [(serial["id"], None)]
    assert w["c"].post("/api/v1/forms/bulk", {"ids": [pk], "action": "delete"}, format="json").json()["done"] == [pk]
    assert Form.objects.get(pk=pk).flags & 2 and w["c"].get(f"/api/v1/forms/{pk}").status_code == 404


def test_field_settings_and_what_is_fixed(w):
    out = made(w, {"title": "Net", "fields": [{"label": "Host", "name": "host"}, {"label": "Nameless"}]})
    pk = out["values"]["id"]
    host, nameless = out["fields"]
    r = put(w, pk, host["id"], {"hint": "<b>name</b>", "flags": {"required_for_users": True, "visible_to_users": False},
                                "configuration": {"validator": "regex", "regex": "^h-", "length": "40"}})
    assert r.status_code == 200, r.content
    stored = json.loads(FormField.objects.get(pk=host["id"]).configuration)
    assert stored == {"validator": "regex", "regex": "/^h-/iu", "length": 40}
    assert r.json()["flags"]["required_for_users"] and not r.json()["flags"]["visible_to_users"]
    assert "configuration.regex" in put(w, pk, host["id"], {"configuration": {"regex": "("}}).json()["errors"]
    assert "configuration.rows" in put(w, pk, host["id"], {"configuration": {"rows": 1}}).json()["errors"]
    assert put(w, pk, nameless["id"], {"flags": {"required_for_agents": True}}).status_code == 422
    FormField.objects.filter(pk=host["id"]).update(flags=0x20000 | 0x20 | 0x1001)
    assert "flags.visible_to_agents" in put(w, pk, host["id"], {"flags": {"visible_to_agents": False}}).json()["errors"]
    assert "fields.0.delete" in patch(w, pk, {"fields": [{"id": host["id"], "delete": True}]}).json()["errors"]
