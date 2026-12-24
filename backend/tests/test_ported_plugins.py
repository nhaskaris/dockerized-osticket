"""The plugins ported from the PHP .phar ones, installed the way an administrator does it."""

import io
import json
import zipfile
from pathlib import Path

import pytest
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from api import files, plugins
from osticket.models import Form, FormField, List, ListItem, ThreadCollaborator
from osticket_plugin import loading, manifest, testing
from tests import factories as f
from tests.test_api_ticket_more import ALL, login, role
from tests.test_portal_account import config
from tests.test_portal_open import topic  # noqa: F401

PASSWORD = f.PASSWORD
SOURCE = Path(__file__).resolve().parent.parent / "plugins"
NAMES = sorted(p.name for p in SOURCE.iterdir() if (p / "plugin.json").is_file())


def module(name):
    return loading.load_module(SOURCE / name)


@pytest.mark.parametrize("name", NAMES)
def test_every_plugin_is_well_formed(name):
    assert manifest.load(SOURCE / name)["id"] == name
    assert loading.handlers(module(name))


def test_all_eight_are_there():
    assert NAMES == ["audit", "passthru", "password-policy", "project-head-sync", "recaptcha", "storage-fs", "storage-s3",
                     "turnstile"]


def test_password_rules():
    policy = module("password-policy")
    settings = {"length": 12, "maxlength": 20, "classes": "3", "entropy": "0", "expires": "30", "onlogin": False}
    assert policy.problem("Abcdefgh1234", settings) is None
    assert "short" in policy.problem("Ab1", settings)
    assert "long" in policy.problem("Abcdefgh1234" * 2, settings)
    assert "complexity" in policy.problem("abcdefghijklmn", settings)
    assert "strong" in policy.problem("Abcdefgh1234", settings | {"entropy": "108"})
    old = plugins.SignedIn("agent", "a", "Abcdefgh1234", 31, settings=settings)
    policy.after_sign_in(old)
    assert old.new_password_required


def test_captcha_refuses_without_a_passing_answer(monkeypatch):
    captcha = module("turnstile")
    settings = {"site_key": "s", "secret_key": "k", "scope_agent": True}
    draft = lambda token: plugins.SignInDraft("agent", "a", "1.2.3.4", token, settings=settings)  # noqa: E731
    with pytest.raises(testing.Refused):
        captcha.verify(draft(""))
    for answer in (False, None):
        monkeypatch.setattr(captcha, "ask", lambda *a, answer=answer: answer)
        with pytest.raises(testing.Refused):
            captcha.verify(draft("token"))
    monkeypatch.setattr(captcha, "ask", lambda *a: True)
    captcha.verify(draft("token"))
    assert captcha.widget(settings)["scopes"] == ["agent"]


def test_passthru_needs_the_secret():
    passthru = module("passthru")
    settings = {"user_header": "X-Remote-User", "secret_header": "X-Proxy-Secret", "secret": "s" * 32}
    ask = lambda headers, **change: passthru.from_proxy(plugins.Request(headers, "1.2.3.4", settings | change))  # noqa: E731
    assert ask({"x-remote-user": "maria"}) is None
    assert ask({"x-remote-user": "maria", "x-proxy-secret": "wrong"}) is None
    assert ask({"x-remote-user": "maria", "x-proxy-secret": "s" * 32}) == "maria"
    assert ask({"x-remote-user": "maria", "x-proxy-secret": ""}, secret="") is None


def test_folder_storage_keeps_the_php_layout(tmp_path):
    folder = module("storage-fs").Folder()
    folder.write("abc123", b"hello", {"path": str(tmp_path)})
    assert (tmp_path / "a" / "abc123").read_bytes() == b"hello"
    assert folder.read("abc123", "", {"path": str(tmp_path)}) == b"hello"
    folder.delete("abc123", "", {"path": str(tmp_path)})
    assert not (tmp_path / "a" / "abc123").exists()
    with pytest.raises(ValueError):
        folder.read("../etc", "", {"path": str(tmp_path)})


def test_s3_signature_matches_the_published_example():
    headers = {"host": "examplebucket.s3.amazonaws.com", "range": "bytes=0-9",
               "x-amz-content-sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
               "x-amz-date": "20130524T000000Z"}
    signed = module("storage-s3").signature("GET", "/test.txt", headers, headers["x-amz-content-sha256"],
                                            "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1", "20130524T000000Z")
    assert signed[2] == "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"


def test_project_head_is_added_told_and_the_old_one_removed():
    sync = module("project-head-sync")
    items = [{"id": 1, "value": "100", "properties": {"head_email": "old@example.org"}},
             {"id": 2, "value": "200", "properties": {"head_email": "New@example.org"}}]
    ticket = testing.FakeTicket(lists={"Projects": items}, collaborators=["old@example.org"],
                                answers=[{"name": "project", "label": "Project", "item": items[1]}])
    settings = {"project_field_name": "project", "project_list": "Projects", "head_email_property": "head_email",
                "subject": "#{number} {project}", "body": "<p>{subject} {link}</p>"}
    testing.fire(loading.handlers(sync), "ticket.created", settings, ticket)
    testing.fire(loading.handlers(sync), "ticket.edited", settings, ticket)
    assert ticket.collaborators == ["new@example.org"]
    assert [(to, subject) for to, subject, _ in ticket.sent] == [("new@example.org", "#100001 200")]


def install(client, name, values=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for path in (SOURCE / name).iterdir():
            if path.is_file():
                archive.writestr(path.name, path.read_bytes())
    out.seek(0)
    out.name = f"{name}.zip"
    staged = client.post("/api/v1/plugins", {"file": out}, format="multipart")
    assert staged.status_code == 200, staged.data
    installed = client.post(f"/api/v1/plugins/{name}/install", {"token": staged.data["token"], "password": PASSWORD},
                            format="json")
    assert installed.status_code == 201, installed.data
    made = client.post(f"/api/v1/plugins/{name}/instances", {"name": "one", "enabled": True, "settings": values or {}},
                       format="json")
    assert made.status_code == 201, made.data
    assert client.post("/api/v1/plugins/bulk", {"action": "enable", "ids": [name]}, format="json").data["done"] == [name]


@pytest.fixture
def w(topic, settings, tmp_path):  # noqa: F811
    settings.OST_PLUGINS_DIR, settings.OST_SECRET_SALT = str(tmp_path / "plugins"), "test-salt"
    admin = f.staff("boss", topic.dept, isadmin=True, role=role(ALL))
    agent = f.staff("ann", topic.dept, role=role(ALL))
    return dict(c=login(admin), topic=topic, agent=agent, admin=admin, karen=f.end_user())


@pytest.mark.django_db
def test_password_policy_is_asked_wherever_a_password_is_set(w):
    install(w["c"], "password-policy", {"length": 30, "maxlength": 128, "classes": "0", "entropy": "0"})
    with pytest.raises(ValidationError, match="at least 30"):
        validate_password("Correct-horse-9-battery")


@pytest.mark.django_db
def test_captcha_guards_the_sign_in(w, monkeypatch):
    install(w["c"], "turnstile", {"site_key": "site", "secret_key": "secret", "scope_agent": True, "scope_user": False})
    anonymous = APIClient()
    shown = anonymous.get("/api/v1/auth/challenges").data["challenges"]
    assert shown[0]["site_key"] == "site" and "secret" not in json.dumps(shown)
    refused = anonymous.post("/api/v1/auth/sessions", {"username": "ann", "password": PASSWORD}, format="json")
    assert refused.status_code == 422 and refused.json()["type"].endswith("refused-by-plugin")


@pytest.mark.django_db
def test_captcha_guards_every_public_form(w):
    config(client_registration="public", allow_pw_reset="1")
    install(w["c"], "turnstile", {"site_key": "site", "secret_key": "secret"})
    anonymous = APIClient()
    scopes = anonymous.get("/api/v1/auth/challenges").data["challenges"][0]["scopes"]
    assert scopes == ["agent", "user", "guest_ticket", "register", "reset", "status"]
    for path, body in (("portal/accounts", {"name": "New Person", "email": "new@example.org"}),
                       ("portal/password-resets", {"username": "new@example.org"}),
                       ("auth/password-resets", {"username": "ann"}),
                       ("portal/status/subscriptions", {"email": "new@example.org"})):
        refused = anonymous.post(f"/api/v1/{path}", body, format="json")
        assert refused.status_code == 422 and refused.json()["type"].endswith("refused-by-plugin"), (path, refused.content)


@pytest.mark.django_db
def test_passthru_signs_the_agent_in(w):
    secret = "x" * 32
    install(w["c"], "passthru", {"user_header": "X-Remote-User", "secret_header": "X-Proxy-Secret", "secret": secret})
    path = "/api/v1/auth/sessions/passthru"
    assert APIClient().post(path, HTTP_X_REMOTE_USER="ann").status_code == 401
    client = APIClient()
    r = client.post(path, HTTP_X_REMOTE_USER="DOMAIN\\ann", HTTP_X_PROXY_SECRET=secret)
    assert r.status_code == 201, r.data
    assert client.get("/api/v1/me").data["username"] == "ann"


@pytest.mark.django_db
def test_attachments_go_to_the_folder_and_come_back(w, tmp_path):
    before = files.store("old.txt", b"in the database")
    (tmp_path / "att").mkdir()
    install(w["c"], "storage-fs", {"path": str(tmp_path / "att"), "new_files": True})
    stored = files.store("new.txt", b"on disk")
    assert stored.bk == "F" and files.content(stored) == b"on disk"
    assert (tmp_path / "att" / stored.key[0] / stored.key).read_bytes() == b"on disk"
    assert before.bk == "D" and files.content(before) == b"in the database"
    assert files.delete_content(stored) and not (tmp_path / "att" / stored.key[0] / stored.key).exists()


@pytest.mark.django_db
def test_audit_writes_to_the_audit_table(w):
    with connection.cursor() as cursor:
        cursor.execute("CREATE TABLE ost_audit (object_type char(1), object_id int, event_id int, staff_id int,"
                       " user_id int, data text, ip varchar(64), timestamp datetime)")
    install(w["c"], "audit", {"sign_ins": True, "changes": True})
    made = w["c"].post("/api/v1/teams", {"name": "Night shift"}, format="json")
    assert made.status_code == 201, made.data
    client = APIClient()
    assert client.post("/api/v1/auth/sessions", {"username": "ann", "password": PASSWORD}, format="json").status_code == 201
    with connection.cursor() as cursor:
        cursor.execute("SELECT object_type, object_id, staff_id FROM ost_audit ORDER BY rowid")
        rows = cursor.fetchall()
    assert ("E", made.data["values"]["id"], w["admin"].pk) in rows
    assert ("S", w["agent"].pk, w["agent"].pk) in rows


@pytest.mark.django_db
def test_project_head_sync_on_a_real_ticket(w, django_capture_on_commit_callbacks):
    now = timezone.now()
    List.objects.create(pk=1, name="Ticket Statuses", sort_mode="SortCol", masks=0, type="ticket-status", configuration="",
                        created=now, updated=now)
    listing = List.objects.create(name="Projects", name_plural="Projects", sort_mode="Alpha", masks=0, type="",
                                  configuration="", created=now, updated=now)
    item = ListItem.objects.create(list=listing, status=1, value="100", sort=1,
                                   properties=json.dumps({"head_email": "head@example.org"}))
    form = Form.objects.filter(type="T").first()
    field = FormField.objects.create(form=form, flags=13057, type=f"list-{listing.pk}", label="Project", name="project",
                                     configuration="", sort=9, hint="", created=now, updated=now)
    install(w["c"], "project-head-sync", {"project_field_name": "project", "project_list": "Projects",
                                          "head_email_property": "head_email"})
    with django_capture_on_commit_callbacks(execute=True):
        r = w["c"].post("/api/v1/tickets", {"user": w["karen"].pk, "topic": w["topic"].pk, "subject": "s", "text": "t",
                                            "fields": {str(field.pk): str(item.pk)}}, format="json")
    assert r.status_code == 201, r.data
    heads = [c.user.default_email.address for c in ThreadCollaborator.objects.all()]
    assert heads == ["head@example.org"], plugins.all_rows()["project-head-sync"].get("error")


@pytest.mark.django_db
def test_a_custom_list_field_is_saved_and_shown(w):
    now = timezone.now()
    listing = List.objects.create(pk=7, name="Rooms", sort_mode="Alpha", masks=0, type="", configuration="", created=now, updated=now)
    room = ListItem.objects.create(list=listing, status=1, value="B12", sort=1)
    field = FormField.objects.create(form=Form.objects.filter(type="T").first(), flags=13057, type="list-7", label="Room",
                                     name="room", configuration="", sort=9, hint="", created=now, updated=now)
    made = w["c"].post("/api/v1/tickets", {"user": w["karen"].pk, "topic": w["topic"].pk, "subject": "s", "text": "t",
                                           "fields": {str(field.pk): str(room.pk)}}, format="json")
    assert made.status_code == 201, made.data
    shown = json.dumps(w["c"].get(f"/api/v1/tickets/{made.data['id']}/fields").data)
    assert "B12" in shown


def test_s3_asks_for_the_object_under_its_bucket(monkeypatch):
    s3 = module("storage-s3")
    asked = []

    def answer(request, timeout):
        asked.append(request.full_url)
        return io.BytesIO(b"ok")

    monkeypatch.setattr(s3.urllib.request, "urlopen", answer)
    s3.S3().read("abc", "", {"bucket": "files", "folder": "/att/", "endpoint": "https://host:9000/"})
    assert asked == ["https://host:9000/files/att/abc"]
