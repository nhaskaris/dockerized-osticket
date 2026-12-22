import pytest

from osticket.models import Config, Email, Queue
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


def config(key):
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first()


@pytest.fixture
def w():
    support = f.dept("Support")
    boss = f.staff("boss", support, isadmin=True)
    return dict(support=support, c=login(boss), bob=f.staff("bob", support))


def put(w, group, data):
    return w["c"].put(f"/api/v1/settings/{group}", data, format="json")


@pytest.mark.parametrize("group", ["kb", "agents", "users", "tasks", "emails", "tickets", "system"])
def test_every_group_is_read_by_administrators_only(w, group):
    assert login(w["bob"]).get(f"/api/v1/settings/{group}").status_code == 403
    r = w["c"].get(f"/api/v1/settings/{group}")
    assert r.status_code == 200 and r.json()["values"]


def test_only_what_is_sent_changes(w):
    assert put(w, "kb", {"enable_kb": True, "restrict_kb": False}).status_code == 200
    assert (config("enable_kb"), config("restrict_kb"), config("enable_premade")) == ("1", "0", None)
    assert put(w, "kb", {"enable_kb": "yes"}).status_code == 422
    assert put(w, "kb", {"helpdesk_title": "x"}).status_code == 422
    assert put(w, "logo", {}).status_code == 404


def test_choices_and_numbers_are_checked(w):
    r = put(w, "agents", {"agent_avatar": "nope", "pw_reset_window": 0, "staff_max_logins": "4"})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"agent_avatar", "pw_reset_window"}
    assert config("staff_max_logins") is None
    assert put(w, "agents", {"agent_avatar": "gravatar.retro", "staff_max_logins": 4}).status_code == 200
    assert config("staff_max_logins") == "4"


def test_an_active_alert_needs_a_recipient(w):
    assert "message_alert_active" in put(w, "tickets", {"message_alert_active": True}).json()["errors"]
    assert put(w, "tickets", {"message_alert_active": True, "message_alert_assigned": True}).status_code == 200
    assert put(w, "tickets", {"message_alert_assigned": False}).status_code == 422
    assert put(w, "tickets", {"ticket_number_format": "ABC"}).status_code == 422


def test_queue_order_is_kept(w):
    q = Queue.objects.create(parent=None, default_sort=None, flags=0, staff=None, sort=1, title="Open", root="T", path="/1/",
                             created=f.NOW, updated=f.NOW)
    assert put(w, "tickets", {"queue_order": {str(q.pk): 5}}).status_code == 200
    q.refresh_from_db()
    assert q.sort == 5


def test_the_admin_address_is_not_a_system_one(w):
    Email.objects.create(noautoresp=0, priority=None, dept=None, topic=None, email="help@example.com", name="Help",
                         created=f.NOW, updated=f.NOW)
    assert "admin_email" in put(w, "emails", {"admin_email": "help@example.com"}).json()["errors"]
    assert put(w, "emails", {"admin_email": "root@example.com"}).status_code == 200
    assert "reply_separator" in put(w, "emails", {"strip_quoted_reply": True}).json()["errors"]


def test_system_settings_are_stored_as_osticket_does(w):
    r = put(w, "system", {"helpdesk_title": 'Help "A & B"', "secondary_langs": [], "force_https": False})
    assert r.status_code == 200, r.content
    assert config("helpdesk_title") == "Help &quot;A &amp; B&quot;"
    assert r.json()["values"]["helpdesk_title"] == 'Help "A & B"'
    for bad in ({"header_color": "red;}"}, {"helpdesk_url": "javascript:alert(1)"}, {"default_timezone": "Mars/Base"},
                {"secondary_langs": ["xx"]}, {"helpdesk_title": "<script>"}):
        assert put(w, "system", bad).status_code == 422, bad


def test_an_administrator_cannot_lock_themselves_out(w):
    assert "acl" in put(w, "system", {"acl": "10.9.9.9", "acl_backend": 3}).json()["errors"]
    assert put(w, "system", {"acl": "127.0.0.1", "acl_backend": 3}).status_code == 200
    assert "acl" in put(w, "system", {"acl": ""}).json()["errors"]


def test_empty_language_logos_as_php_writes_them(w):
    Config.objects.create(namespace="core", key="lang_logos", value="[]", updated=f.NOW)
    values = w["c"].get("/api/v1/settings/system").json()["values"]
    assert values["lang_logos"] == {}
    assert put(w, "system", {"lang_logos": values["lang_logos"]}).status_code == 200
