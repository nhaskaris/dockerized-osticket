import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from osticket.models import File, FileChunk
from tests import factories as f
from tests.test_api_ticket_more import login

pytestmark = pytest.mark.django_db


def png(width, height):
    out = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(out, "PNG")
    return SimpleUploadedFile("logo.png", out.getvalue(), "image/png")


def test_upload_choose_and_delete_a_logo():
    c = login(f.staff("boss", f.dept("Support"), isadmin=True))
    send = lambda upload, kind="logo": c.put("/api/v1/settings/logo", {"file": upload, "kind": kind}, format="multipart")  # noqa: E731
    assert "file" in send(png(10, 10)).json()["errors"]
    assert "file" in send(SimpleUploadedFile("a.png", b"<svg/>", "image/png")).json()["errors"]
    r = send(png(40, 10))
    assert r.status_code == 201, r.content
    logo = r.json()["logos"][0]
    assert c.get(logo["url"])["Content-Type"] == "image/png"
    patch = lambda data: c.patch("/api/v1/settings/logo", data, format="json")  # noqa: E731
    assert "staff_backdrop_id" in patch({"staff_backdrop_id": logo["id"]}).json()["errors"]
    assert patch({"staff_logo_id": logo["id"]}).json()["logos"][0]["used"]
    delete = lambda: c.delete("/api/v1/settings/logo", {"id": logo["id"]}, format="json")  # noqa: E731
    assert delete().status_code == 409
    patch({"staff_logo_id": 0})
    assert delete().json()["logos"] == []
    assert not File.objects.exists() and not FileChunk.objects.exists()
