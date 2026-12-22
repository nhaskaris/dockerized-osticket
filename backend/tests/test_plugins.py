import io
import zipfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from api import grants  # noqa: F401
from osticket.models import Config, ThreadCollaborator, ThreadEntry, Ticket
from osticket_plugin import kit
from tests import factories as f
from tests.test_api_ticket_more import ALL, login, role
from tests.test_portal_open import topic  # noqa: F401

pytestmark = pytest.mark.django_db

PASSWORD = f.PASSWORD


@pytest.fixture
def w(topic, settings, tmp_path):  # noqa: F811
    settings.OST_PLUGINS_DIR, settings.OST_SECRET_SALT = str(tmp_path), "test-salt"
    admin = f.staff("boss", topic.dept, isadmin=True, role=role(ALL))
    return dict(c=login(admin), topic=topic, karen=f.end_user(), agent=f.staff("ann", topic.dept, role=role(ALL)))


def zipped(files: dict) -> SimpleUploadedFile:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return SimpleUploadedFile("p.zip", buffer.getvalue(), "application/zip")


def install(w, files, plugin_id="my-plugin"):
    preview = w["c"].post("/api/v1/plugins", {"file": zipped(files)}, format="multipart")
    assert preview.status_code == 200, preview.content
    r = w["c"].post(f"/api/v1/plugins/{plugin_id}/install", {"token": preview.json()["token"], "password": PASSWORD}, format="json")
    assert r.status_code == 201, r.content
    return r.json()


def switch_on(w, values, plugin_id="my-plugin"):
    r = w["c"].post(f"/api/v1/plugins/{plugin_id}/instances", {"name": "one", "enabled": True, "settings": values}, format="json")
    assert r.status_code == 201, r.content
    assert w["c"].post("/api/v1/plugins/bulk", {"ids": [plugin_id], "action": "enable"}, format="json").json()["done"]
    return r.json()


def open_ticket(w, subject="Printer"):
    return w["c"].post("/api/v1/tickets", {"user": w["karen"].pk, "topic": w["topic"].pk, "subject": subject, "text": "y"}, format="json")


def test_every_template_installs_from_the_starter_kit(w):
    for template in kit.TEMPLATES:
        got = w["c"].get(f"/api/v1/plugins/starter-kit?template={template}&id=p-{template}&name=Mine")
        assert got.status_code == 200
        upload = SimpleUploadedFile("kit.zip", got.content, "application/zip")
        assert w["c"].post("/api/v1/plugins", {"file": upload}, format="multipart").status_code == 200
    assert len(w["c"].get("/api/v1/plugins/templates").json()["results"]) == 3


def test_a_plugin_is_installed_switched_on_and_reacts_without_a_restart(w, django_capture_on_commit_callbacks):
    out = install(w, kit.files("check", "my-plugin", "Words"))
    assert not out["enabled"] and out["reacts_to"]
    assert open_ticket(w, "lottery").status_code == 201
    switch_on(w, {"words": "lottery"})
    refused = open_ticket(w, "lottery")
    assert refused.status_code == 422 and "lottery" in refused.json()["errors"]["plugin"][0]

    newer = kit.files("check", "my-plugin", "Words")
    newer["plugin.py"] = newer["plugin.py"].replace("cannot be opened here", "is not accepted")
    newer["plugin.json"] = newer["plugin.json"].replace('"1.0"', '"1.1"')
    assert install(w, newer)["previous_version"] == "1.0"
    assert "not accepted" in open_ticket(w, "lottery").json()["errors"]["plugin"][0]
    assert w["c"].post("/api/v1/plugins/my-plugin/rollback").json()["version"] == "1.0"
    assert "cannot be opened" in open_ticket(w, "lottery").json()["errors"]["plugin"][0]
    assert w["c"].post("/api/v1/plugins/bulk", {"ids": ["my-plugin"], "action": "delete"}, format="json").json()["done"]
    assert open_ticket(w, "lottery").status_code == 201


def test_events_reach_the_plugin_and_failures_switch_it_off(w, django_capture_on_commit_callbacks):
    code = '''from osticket_plugin import on


@on("ticket.created")
def note(event):
    if event.settings["token"] == "boom":
        raise RuntimeError("boom")
    event.ticket.add_note("seen " + event.settings["token"])
    event.ticket.add_collaborator("head@example.org")
'''
    manifest = '{"id": "my-plugin", "name": "N", "version": "1", "settings": [{"key": "token", "type": "secret", "label": "Token"}]}'
    install(w, {"folder/plugin.json": manifest, "folder/plugin.py": code})
    made = switch_on(w, {"token": "s3cret"})
    assert made["instance_list"][0]["settings"]["token"] == {"set": True}
    assert "s3cret" not in Config.objects.get(namespace="pyplugins").value
    with django_capture_on_commit_callbacks(execute=True):
        assert open_ticket(w).status_code == 201
    ticket = Ticket.objects.get()
    assert ThreadEntry.objects.filter(thread__object_id=ticket.pk, type="N", body="seen s3cret").exists()
    assert ThreadCollaborator.objects.count() == 1

    w["c"].patch("/api/v1/plugins/my-plugin/instances/1", {"settings": {"token": "boom"}}, format="json")
    for _ in range(10):
        with django_capture_on_commit_callbacks(execute=True):
            assert open_ticket(w).status_code == 201
    shown = w["c"].get("/api/v1/plugins/my-plugin").json()
    assert not shown["enabled"] and "boom" in shown["error"]


def test_who_may_install_and_what_is_refused(w):
    assert login(w["agent"]).get("/api/v1/plugins").status_code == 403
    files = kit.files("check", "my-plugin", "Words")
    preview = w["c"].post("/api/v1/plugins", {"file": zipped(files)}, format="multipart").json()
    wrong = w["c"].post("/api/v1/plugins/my-plugin/install", {"token": preview["token"], "password": "nope"}, format="json")
    assert wrong.status_code == 422 and not Config.objects.filter(namespace="pyplugins").exists()
    for bad in ({"plugin.py": "x = 1"}, {**files, "../out.py": "x"}, {**files, "plugin.py": "def ("},
                {**files, "plugin.py": "x = 1"}):
        r = w["c"].post("/api/v1/plugins", {"file": zipped(bad)}, format="multipart")
        assert r.status_code == 422, bad.keys()
    phar = SimpleUploadedFile("old.phar", b"<?php", "application/octet-stream")
    assert "phar" in w["c"].post("/api/v1/plugins", {"file": phar}, format="multipart").json()["detail"]
