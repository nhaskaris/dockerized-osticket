import pytest

from api import richtext
from osticket.models import Attachment, File, FileChunk, ThreadEntry
from tests import factories as f
from tests import test_api_ticket_actions as base

pytestmark = pytest.mark.django_db
login, url, world = base.login, base.url, base.world


def test_sanitiser_keeps_formatting_and_drops_scripts():
    dirty = ('<p style="color:red;position:fixed;background:url(x)">Hi <b>there</b></p><script>alert(1)</script>'
             '<a href="javascript:alert(1)" onclick="x()">bad</a><a href="https://example.org">ok</a>'
             '<img src="https://example.org/a.png" onerror="x()"><iframe src="//evil"></iframe>')
    out = richtext.clean(dirty)
    assert "script" not in out and "iframe" not in out and "onclick" not in out and "onerror" not in out
    assert "javascript:" not in out and "position" not in out and "url(" not in out
    assert "<b>there</b>" in out and 'href="https://example.org"' in out and "color: red" in out.replace("color:red", "color: red")
    assert richtext.is_blank("<p>&nbsp;</p><br>") and not richtext.is_blank("<p>x</p>")


def test_html_reply_is_cleaned_and_stored_as_html(world):
    r = login(world["ann"]).post(url(world["t"], "/entries"), {"type": "note", "format": "html", "body": "<p>Hi <script>x</script><i>there</i></p>"}, format="json")
    assert r.status_code == 201, r.content
    e = ThreadEntry.objects.get(type="N")
    assert e.format == "html" and e.body == "<p>Hi <i>there</i></p>"


def test_upload_attach_and_download(world):
    c = login(world["ann"])
    up = c.post("/api/v1/uploads", {"file": __import__("django.core.files.uploadedfile", fromlist=["x"]).SimpleUploadedFile("notes.txt", b"hello world", "text/plain")}, format="multipart")
    assert up.status_code == 201, up.content
    item = up.json()["results"][0]
    assert item["name"] == "notes.txt" and item["size"] == 11
    assert File.objects.count() == 1 and FileChunk.objects.get().filedata == b"hello world" and File.objects.get().bk == "D"
    r = c.post(url(world["t"], "/entries"), {"type": "note", "body": "see file", "attachments": [item["token"]]}, format="json")
    assert r.status_code == 201, r.content
    att = Attachment.objects.get()
    assert att.type == "H" and att.object_id == r.json()["entry"]["id"]
    body = c.get(url(world["t"])).json()
    assert body["thread"]["entries"][-1]["attachments"][0]["name"] == "notes.txt"
    d = c.get(url(world["t"], f"/attachments/{att.pk}"))
    assert d.status_code == 200 and b"".join(d.streaming_content if d.streaming else [d.content]) == b"hello world"
    assert "attachment" in d["Content-Disposition"] and d["X-Content-Type-Options"] == "nosniff"
    assert c.post(url(world["t"], "/entries"), {"type": "note", "body": "x", "attachments": ["999.nokey"]}, format="json").status_code == 422


def test_upload_limits(world):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from osticket.models import Config
    c = login(world["ann"])
    Config.objects.create(namespace="core", key="max_file_size", value="5", updated=f.NOW)
    assert c.post("/api/v1/uploads", {"file": SimpleUploadedFile("a.txt", b"123456")}, format="multipart").status_code == 413
    Config.objects.filter(key="max_file_size").update(value="100")
    Config.objects.create(namespace="core", key="allowed_filetypes", value=".pdf, .png", updated=f.NOW)
    assert c.post("/api/v1/uploads", {"file": SimpleUploadedFile("a.exe", b"MZ")}, format="multipart").status_code == 422
    assert c.post("/api/v1/uploads", {"file": SimpleUploadedFile("a.pdf", b"%PDF")}, format="multipart").status_code == 201


def test_signature_pictures_are_kept_and_shown(world):
    from django.core.files.uploadedfile import SimpleUploadedFile
    c = login(world["ann"])
    up = c.post("/api/v1/uploads", {"file": SimpleUploadedFile("logo.png", b"\x89PNG fake", "image/png")}, format="multipart")
    token = up.json()["results"][0]["token"]
    key = token.split(".")[1]
    r = c.patch("/api/v1/me/profile", {"signature": f'<img src="cid:{key}">', "signature_uploads": [token]}, format="json")
    assert r.status_code == 200, r.content
    shown = f"/api/v1/me/signature/pictures/{key}"
    assert shown in r.json()["signature"]
    assert Attachment.objects.get().type == "S" and world["ann"].__class__.objects.get(pk=world["ann"].pk).signature == f'<img src="cid:{key}">'
    assert c.get(shown).status_code == 200 and c.get("/api/v1/me/signature/pictures/nothing").status_code == 404
    again = c.patch("/api/v1/me/profile", {"signature": r.json()["signature"]}, format="json")
    assert again.status_code == 200 and Attachment.objects.count() == 1
    assert c.patch("/api/v1/me/profile", {"signature": "<p>text</p>"}, format="json").status_code == 200
    assert not Attachment.objects.exists()


def test_locale_choices_follow_the_enabled_languages(world):
    options = login(world["ann"]).get("/api/v1/me/profile").json()["options"]
    codes = {x["code"] for x in options["locales"]}
    assert "en_GB" in codes and not any(x.startswith("fr") for x in codes)


def test_sign_in_screen_without_a_session(world):
    from rest_framework.test import APIClient

    from osticket.models import Config
    Config.objects.create(namespace="core", key="allow_pw_reset", value="0", updated=f.NOW)
    r = APIClient().get("/api/v1/auth/config").json()
    assert r["allow_reset"] is False and r["logo"] == "" and r["signed_in"] is False
    assert APIClient().get("/api/v1/auth/logo").status_code == 404


def test_a_profile_that_was_never_saved_can_be_sent_back_whole(world):
    c = login(world["ann"])
    sent = c.get("/api/v1/me/profile").json()
    for key in ("id", "username", "avatar", "options", "can_change_password", "must_change_password"):
        sent.pop(key)
    r = c.patch("/api/v1/me/profile", sent, format="json")
    assert r.status_code == 200, r.content
