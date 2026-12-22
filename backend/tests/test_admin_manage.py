import hashlib

import pytest

from osticket.models import ApiKey, Config, Content, Department, FilterRule, Sla, Ticket
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    support = f.dept("Support")
    boss = f.staff("boss", support, isadmin=True)
    return dict(support=support, c=login(boss), bob=f.staff("bob", support))


def post(w, path, data):
    return w["c"].post(f"/api/v1/{path}", data, format="json")


def patch(w, path, data):
    return w["c"].patch(f"/api/v1/{path}", data, format="json")


def add(w, path, data):
    r = post(w, path, data)
    assert r.status_code == 201, r.content
    return r.json()


@pytest.mark.parametrize("name", ["sla-plans", "ban-rules", "api-keys", "pages"])
def test_managed_lists_are_for_administrators(w, name):
    bob = login(w["bob"])
    for path in (name, f"{name}/form"):
        assert bob.get(f"/api/v1/{path}").status_code == 403
        assert w["c"].get(f"/api/v1/{path}").status_code == 200
    assert bob.post(f"/api/v1/{name}/bulk", {"ids": [1], "action": "delete"}, format="json").status_code == 403


def test_sla_plans_and_what_uses_them(w):
    keep = add(w, "sla-plans", {"name": "Default", "grace_period": 24})["values"]["id"]
    pk = add(w, "sla-plans", {"name": "Fast", "grace_period": 1, "transient": True})["values"]["id"]
    Config.objects.create(namespace="core", key="default_sla_id", value=str(keep), updated=f.NOW)
    assert post(w, "sla-plans", {"name": "fast", "grace_period": 1}).status_code == 422
    assert post(w, "sla-plans", {"name": "x"}).status_code == 422
    assert patch(w, f"sla-plans/{pk}", {"grace_period": 9000}).status_code == 422
    assert patch(w, f"sla-plans/{pk}", {"is_active": False}).json()["values"]["transient"] is True
    assert Sla.objects.get(pk=pk).flags == 0x8
    ticket = f.ticket("t", w["support"])
    Ticket.objects.filter(pk=ticket.pk).update(sla_id=pk)
    Department.objects.update(sla=pk)
    r = post(w, "sla-plans/bulk", {"ids": [pk, keep], "action": "delete"}).json()
    assert r["done"] == [pk] and r["failed"][0]["id"] == keep
    ticket.refresh_from_db()
    assert ticket.sla_id == keep and not Department.objects.get().sla_id


def test_banned_addresses(w):
    pk = add(w, "ban-rules", {"email": "spam@example.com"})["values"]["id"]
    assert post(w, "ban-rules", {"email": "SPAM@example.com"}).status_code == 422
    assert post(w, "ban-rules", {"email": "nonsense"}).status_code == 422
    assert post(w, "ban-rules/bulk", {"ids": [pk], "action": "disable"}).json()["done"] == [pk]
    assert w["c"].get("/api/v1/ban-rules").json()["results"][0]["is_active"] is False
    assert post(w, "ban-rules/bulk", {"ids": [pk], "action": "delete"}).json()["done"] == [pk]
    assert not FilterRule.objects.exists()


def test_api_keys_show_their_secret_once(w):
    assert post(w, "api-keys", {"ip_address": "nowhere"}).status_code == 422
    made = add(w, "api-keys", {"ip_address": "10.0.0.1", "expires": "2027-01-31", "extra_ips": "10.0.1.0/24"})
    pk, secret = made["values"]["id"], made["secret"]
    key = ApiKey.objects.get()
    assert key.apikey == "sha256:" + hashlib.sha256(secret.encode()).hexdigest() and key.key_prefix == secret[:8]
    r = w["c"].get(f"/api/v1/api-keys/{pk}").json()
    assert "secret" not in r and r["values"]["expires"] == "2027-01-31" and r["values"]["scopes"] == ["read"]
    assert patch(w, f"api-keys/{pk}", {"ip_address": "10.0.0.2"}).status_code == 422
    assert patch(w, f"api-keys/{pk}", {"extra_ips": "10.0.0.0/99"}).status_code == 422
    new = post(w, f"api-keys/{pk}/rotate", {"grace": "1h"}).json()
    old = key.apikey
    key.refresh_from_db()
    assert new["secret"] != secret and key.old_key == old and key.old_until
    assert post(w, f"api-keys/{pk}/rotate", {}).status_code == 200
    key.refresh_from_db()
    assert key.old_key is None


def test_pages_in_use_stay(w):
    pk = add(w, "pages", {"name": "Welcome", "type": "landing", "body": "<p>Hi</p><script>x()</script>"})["values"]["id"]
    assert "script" not in Content.objects.get().body
    assert post(w, "pages", {"name": "welcome", "body": "x"}).status_code == 422
    assert post(w, "pages", {"name": "Empty", "body": "<p></p>"}).status_code == 422
    Config.objects.create(namespace="core", key="landing_page_id", value=str(pk), updated=f.NOW)
    assert patch(w, f"pages/{pk}", {"is_active": False}).status_code == 422
    for action in ("disable", "delete"):
        assert post(w, "pages/bulk", {"ids": [pk], "action": action}).json()["failed"][0]["id"] == pk
    assert w["c"].get("/api/v1/pages").json()["results"][0]["in_use"] is True
