import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from api import admin_system
from osticket.models import Config, Syslog
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


@pytest.fixture
def w(settings, tmp_path):
    support = f.dept("Support")
    settings.OST_ASSETS_DIR = str(tmp_path)
    settings.OST_VERSION_FILE = str(tmp_path / ".version")
    (tmp_path / ".version").write_text("3.1.1\n")
    boss = f.staff("boss", support, isadmin=True)
    return dict(c=login(boss), bob=f.staff("bob", support), folder=tmp_path)


def entry(kind, title, day):
    when = f.NOW.replace(day=day)
    return Syslog.objects.create(log_type=kind, title=title, log="a,b<script>x</script>", logger="", ip_address="",
                                 created=when, updated=when)


@pytest.mark.parametrize("path", ["system-logs", "system/status", "assets"])
def test_only_administrators_see_them(w, path):
    assert login(w["bob"]).get(f"/api/v1/{path}").status_code == 403
    assert w["c"].get(f"/api/v1/{path}").status_code == 200


def test_logs_are_filtered_read_and_deleted(w):
    c = w["c"]
    old, new = entry("Error", "old", 1), entry("Warning", "new", 3)
    assert [r["title"] for r in c.get("/api/v1/system-logs").json()["results"]] == ["new", "old"]
    assert c.get("/api/v1/system-logs?type=Error").json()["count"] == 1
    day = f"{f.NOW:%Y-%m}-03"
    assert c.get(f"/api/v1/system-logs?from={day}&to={day}").json()["count"] == 1
    assert c.get("/api/v1/system-logs?from=2026-13-01").status_code == 422
    text = c.get(f"/api/v1/system-logs/{old.pk}").json()["text"]
    assert "a, b" in text and "<script" not in text
    r = c.post("/api/v1/system-logs/bulk", {"ids": [old.pk, 999], "action": "delete"}, format="json").json()
    assert r["done"] == [old.pk] and r["failed"][0]["id"] == 999
    assert list(Syslog.objects.values_list("pk", flat=True)) == [new.pk]


def test_a_newer_release_is_reported(w, monkeypatch):
    monkeypatch.setattr(admin_system, "_fetch", lambda url: ({"tag_name": "v3.2.0"}, ""))
    r = w["c"].post("/api/v1/system/update-checks").json()
    assert r["available"] and r["latest"] == "v3.2.0" and r["version"] == "3.1.1"
    monkeypatch.setattr(admin_system, "_fetch", lambda url: (None, "No response"))
    r = w["c"].post("/api/v1/system/update-checks").json()
    assert r["error"] == "No response" and r["latest"] == "v3.2.0"
    assert Config.objects.filter(key="update_latest").count() == 1


def test_only_images_get_into_the_folder(w):
    c = w["c"]

    def send(name, data):
        return c.post("/api/v1/assets", {"files": SimpleUploadedFile(name, data)}, format="multipart")

    r = send("../a.php.png", PNG)
    assert r.status_code == 201, r.content
    assert r.json()["done"] == ["a_php.png"]
    for name, data in (("x.php", PNG), ("x.svg", b"<svg/>"), ("x.png", b"<?php"), ("x.webp", b"RIFF0000WAVE")):
        assert send(name, data).status_code == 422
    (w["folder"] / ".htaccess").write_text("keep")
    assert [a["name"] for a in c.get("/api/v1/assets").json()["results"]] == ["a_php.png"]
    assert c.delete("/api/v1/assets/.htaccess").status_code == 404
    assert c.delete("/api/v1/assets/a_php.png").status_code == 204
    assert not (w["folder"] / "a_php.png").exists()


def test_a_language_pack_is_described(monkeypatch, settings, tmp_path):
    (tmp_path / "el.phar").write_bytes(b"x")
    settings.OST_LANGUAGES_DIR = str(tmp_path)
    manifest = b"<?php return array (\n 'Build-Date' => 'Tue, 04 Feb 25',\n 'Language' => 'el_GR',\n 'Version' => 173825,\n);"
    monkeypatch.setattr(admin_system, "phar_member", lambda data, name: manifest)
    pack = admin_system._language_packs()[0]
    assert (pack["built"], pack["language"], pack["version"]) == ("Tue, 04 Feb 25", "el_GR", "173825")
