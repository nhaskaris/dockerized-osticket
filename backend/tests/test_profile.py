import json

import pytest

from osticket.models import Config, Queue, Staff
from tests import factories as f
from tests import test_api_ticket_actions as base

pytestmark = pytest.mark.django_db
login, world = base.login, base.world
URL = "/api/v1/me/profile"


def queue(title, flags=0, staff=0, parent=0):
    return Queue.objects.create(title=title, flags=flags, staff_id=staff, parent_id=parent, sort=1, root="T", path="", created=f.NOW, updated=f.NOW)


def test_profile_needs_a_session():
    from rest_framework.test import APIClient
    assert APIClient().get(URL).status_code == 401


def test_get_profile_with_defaults_and_options(world):
    queue("Open", flags=1)
    queue("Mine", staff=world["ann"].pk)
    queue("Bob's", staff=world["bob"].pk)
    body = login(world["ann"]).get(URL).json()
    assert body["username"] == "ann" and body["firstname"] == "Ann" and "passwd" not in json.dumps(body)
    assert body["thread_order"] == "desc" and body["reply_redirect"] == "Ticket" and body["image_attachments"] == "download"
    assert body["default_queue"] is None and body["paper_size"] == "Letter" and body["can_change_password"] is True
    assert body["avatar"]["url"].startswith("https://www.gravatar.com/avatar/") and body["avatar"]["changeable"] is False
    assert [q["name"] for q in body["options"]["queues"]] == ["Mine", "Open"]
    assert "A4" in body["options"]["paper_sizes"] and "Europe/Athens" in body["options"]["timezones"]
    assert body["options"]["languages"] == []


def test_patch_writes_columns_and_config(world):
    q = queue("Open", flags=1)
    c = login(world["ann"])
    r = c.patch(URL, {"firstname": "Anna", "phone": "+30 210 123 4567", "page_size": 50, "on_vacation": True, "thread_order": "asc",
                      "default_queue": q.pk, "reply_redirect": "Queue", "editor_spacing": "double", "timezone": "Europe/Athens",
                      "signature": "<p>Anna <script>x</script><b>A.</b></p>", "default_signature": "mine", "paper_size": "A4"}, format="json")
    assert r.status_code == 200, r.content
    s = Staff.objects.get(pk=world["ann"].pk)
    assert (s.firstname, s.lastname, s.phone, s.max_page_size, s.onvacation, s.timezone, s.default_paper_size) == \
        ("Anna", "Agent", "+30 210 123 4567", 50, True, "Europe/Athens", "A4")
    assert s.signature == "<p>Anna <b>A.</b></p>" and s.default_signature_type == "mine"
    cfg = dict(Config.objects.filter(namespace=f"staff.{s.pk}").values_list("key", "value"))
    assert cfg == {"thread_view_order": "asc", "default_ticket_queue_id": str(q.pk), "reply_redirect": "Queue", "editor_spacing": "double"}
    body = r.json()
    assert body["thread_order"] == "asc" and body["default_queue"] == q.pk and body["on_vacation"] is True
    # a second save updates the rows instead of adding new ones
    assert c.patch(URL, {"thread_order": "desc", "default_queue": None}, format="json").status_code == 200
    assert Config.objects.filter(namespace=f"staff.{s.pk}", key="thread_view_order").count() == 1
    assert c.get(URL).json()["thread_order"] == "desc" and c.get(URL).json()["default_queue"] is None


def test_what_is_not_sent_is_left_alone(world):
    login(world["ann"]).patch(URL, {"lastname": "Smith"}, format="json")
    s = Staff.objects.get(pk=world["ann"].pk)
    assert s.firstname == "Ann" and s.lastname == "Smith" and s.email == "ann@example.com"


def test_validation(world):
    c = login(world["ann"])

    def errors(payload):
        r = c.patch(URL, payload, format="json")
        assert r.status_code == 422, r.content
        return r.json()["errors"]

    assert "firstname" in errors({"firstname": "<b></b>"})
    assert "email" in errors({"email": "nope"})
    assert "email" in errors({"email": world["bob"].email.upper()})
    from osticket.models import Email
    Email.objects.create(email="support@example.com", name="Support", noautoresp=0, priority=None, dept=None, topic=None, created=f.NOW, updated=f.NOW)
    assert "email" in errors({"email": "Support@example.com"})
    assert "phone" in errors({"phone": "12ab"})
    assert "timezone" in errors({"timezone": "Mars/Base"})
    assert "default_queue" in errors({"default_queue": 999})
    assert "thread_order" in errors({"thread_order": "sideways"})
    assert "language" in errors({"language": "de_DE"})
    assert "default_signature" in errors({"default_signature": "mine"})
    assert c.patch(URL, {}, format="json").status_code == 422
    assert c.patch(URL, {"email": world["ann"].email}, format="json").status_code == 200  # keeping your own address is fine


def test_a_second_language_can_be_chosen_when_it_is_enabled(world):
    Config.objects.create(namespace="core", key="secondary_langs", value="el", updated=f.NOW)
    c = login(world["ann"])
    assert c.get(URL).json()["options"]["languages"] == [{"code": "el", "name": "Ελληνικά (Greek, Modern)"}, {"code": "en_US", "name": "English - US (English)"}]
    assert c.patch(URL, {"language": "el"}, format="json").status_code == 200
    assert Staff.objects.get(pk=world["ann"].pk).lang == "el"


def test_avatar_is_changed_only_with_the_built_in_source(world):
    c = login(world["ann"])
    assert c.put("/api/v1/me/avatar").status_code == 409
    Config.objects.create(namespace="core", key="agent_avatar", value="local.ateam", updated=f.NOW)
    before = c.get(URL).json()["avatar"]
    assert before["changeable"] is True and before["url"].startswith("/avatar.php?uid=") and "mode=ateam" in before["url"]
    r = c.put("/api/v1/me/avatar")
    assert r.status_code == 200 and r.json()["url"] != before["url"]
    code = json.loads(Staff.objects.get(pk=world["ann"].pk).extra)["avatar"]
    assert len(code) == 21 and c.get(URL).json()["avatar"]["url"] == r.json()["url"]
    c.put("/api/v1/me/avatar")
    assert json.loads(Staff.objects.get(pk=world["ann"].pk).extra)["avatar"] != code


def test_phone_numbers_are_stored_formatted_like_the_php():
    from api.phone import format_phone
    assert [format_phone(v) for v in ("5551234", "555.123.4567", "+1 555 123 4567", "", None)] == [
        "555-1234", "(555) 123-4567", "+1 555 123 4567", "", ""]
    assert format_phone("(210) 123-4567 ") == "(210) 123-4567"


def test_language_names_follow_the_php_fallback():
    from api import languages
    assert languages.describe("pt_BR") == "Português - BR (Portuguese)" and languages.describe("el") == "Ελληνικά (Greek, Modern)"
    assert languages.describe("xx_YY") == "xx_YY" and languages.is_rtl("ar_EG") and not languages.is_rtl("el")
