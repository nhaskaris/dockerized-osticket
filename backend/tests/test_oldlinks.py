import io

import pytest
from django.test import Client
from django.utils import timezone
from PIL import Image

from api.mail.messageid import access_token
from osticket.models import Issue, IssueSubscriber, Service
from tests import factories as f
from tests.test_portal_account import config, person


@pytest.fixture
def site(db, settings, tmp_path):
    (tmp_path / "client.html").write_text("<html><head><title>x</title></head><body></body></html>", encoding="utf-8")
    settings.OST_APP_DIR = str(tmp_path)
    settings.OST_SECRET_SALT = "salt-for-tests"
    config(isonline="1", allow_auth_tokens="1", helpdesk_title="Help & <Desk>", client_registration="public",
           status_public="1")
    return Client()


def moved(response):
    assert response.status_code == 302
    return response["Location"]


def test_every_portal_address_serves_the_page(site):
    for path in ("/", "/index.php", "/login.php", "/view.php?id=4", "/pwreset.php?token=abc", "/kb/", "/kb/faq.php?id=2"):
        response = site.get(path)
        assert response.status_code == 200, path
        text = response.content.decode()
        assert "window.OST=" in text and "<title>Help &amp; &lt;Desk&gt;</title>" in text
        assert response["Content-Security-Policy"].startswith("frame-ancestors 'self'; ")
        assert "X-Frame-Options" not in response
    assert '"slug": "terms-of-use"' in site.get("/pages/terms-of-use").content.decode()
    assert moved(site.get("/tickets.php?id=1")) == "/login.php"


def test_the_ticket_link_of_a_mail_signs_in(site):
    user, _ = person("pat@example.com")
    ticket = f.ticket("Printer", f.dept("IT"), user=user)
    created = ticket.created.strftime("%Y-%m-%d %H:%M:%S")
    token = access_token(owner=True, user_id=user.pk, ticket_id=ticket.pk, ticket_created=created)
    assert moved(site.get(f"/view.php?auth={token}")) == f"/tickets.php?id={ticket.pk}"
    assert site.session["portal"]["ticket"] == ticket.pk
    assert site.get(f"/tickets.php?id={ticket.pk}").status_code == 200
    wrong = Client().get(f"/view.php?auth={token[:-1]}{'0' if token[-1] != '0' else '1'}")
    assert wrong.status_code == 200


def test_status_links(site):
    Issue.objects.all().delete()
    row = IssueSubscriber.objects.create(issue_id=0, service_id=0, email="a@example.com", token="a" * 32, confirmed=0,
                                         created=timezone.now())
    assert moved(site.get(f"/status.php?a=confirm&t={'a' * 32}")) == "/status.php"
    row.refresh_from_db()
    assert row.confirmed
    assert "confirmed" in site.get("/api/v1/portal/status").json()["flash"]["text"]
    assert moved(site.get(f"/status.php?a=unsub&t={'a' * 32}")) == "/status.php"
    assert not IssueSubscriber.objects.filter(pk=row.pk).exists()
    service = Service.objects.create(name="Mail", description="", state="operational", sort=1, check_type="heartbeat",
                                     check_token="b" * 32, check_auto=0, check_fails=0, auto_state=0,
                                     updated=timezone.now())
    assert site.get(f"/status.php?a=beat&t={'b' * 32}").content == b"ok\n"
    service.refresh_from_db()
    assert service.last_beat
    assert site.get("/status.php?a=beat&t=nope").status_code == 404


@pytest.mark.parametrize(("old", "new"), [
    ("/scp/", "/scp/app/"),
    ("/scp/settings.php?t=pages", "/scp/app/#/admin/manage/setpages"),
    ("/scp/admin.php", "/scp/app/#/admin/manage/setsystem"),
    ("/scp/teams.php", "/scp/app/#/admin/teams"),
    ("/scp/canned.php?id=4", "/scp/app/#/kb/canned/4"),
    ("/scp/login.php?sso=ok", "/scp/app/?sso=ok#/login"),
    ("/scp/login.php", "/scp/app/#/login"),
    ("/scp/pwreset.php?token=ab/c", "/scp/app/#/reset/ab%2Fc"),
    ("/scp/tickets.php?id=12", "/scp/app/#/ticket/12"),
    ("/scp/tickets.php?number=999", "/scp/app/"),
    ("/scp/tasks.php?id=3", "/scp/app/#/tasks/task/3"),
    ("/scp/users.php?id=5", "/scp/app/#/users/user/5"),
    ("/scp/orgs.php", "/scp/app/#/orgs"),
    ("/scp/faq.php?id=7&a=edit", "/scp/app/#/kb/faq/7/edit"),
    ("/scp/kb.php?cid=2", "/scp/app/#/kb/cat/2"),
])
def test_old_agent_addresses(db, old, new):
    assert moved(Client().get(old)) == new


def test_logos_and_avatars(site, settings, tmp_path):
    assert moved(site.get("/logo.php")) == "/assets/default/images/logo.png"
    assert moved(site.get("/scp/logo.php?dark&1")) == "/scp/images/ost-logo.png"
    settings.OST_ASSETS_DIR = str(tmp_path)
    sprite = Image.new("RGBA", (192, 192), (0, 0, 0, 0))
    sprite.paste((255, 0, 0, 255), (96, 0, 192, 96))
    sprite.save(tmp_path / "avatar-sprite-ateam.png")
    response = site.get("/avatar.php?uid=10&mode=ateam&size=10")
    picture = Image.open(io.BytesIO(response.content))
    assert picture.size == (10, 10) and picture.getpixel((5, 5)) == (255, 0, 0)
    assert site.get("/avatar.php?uid=1").status_code == 400
    assert site.get("/avatar.php?uid=1&mode=ateam&size=900").status_code == 422
