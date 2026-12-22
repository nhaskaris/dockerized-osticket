import pytest
from rest_framework.test import APIClient

from osticket.models import Config, Content, Faq, FaqCategory
from tests import factories as f

pytestmark = pytest.mark.django_db


def config(**values):
    for key, value in values.items():
        Config.objects.update_or_create(namespace="core", key=key, defaults={"value": value, "updated": f.NOW})


def category(name, public=1, parent=None):
    return FaqCategory.objects.create(name=name, ispublic=public, category_pid_id=parent, description="d", notes="",
                                      created=f.NOW, updated=f.NOW)


def faq(cat, question, published=1):
    return Faq.objects.create(category=cat, question=question, answer="<p>Answer <script>x()</script></p>",
                              ispublished=published, keywords="", notes="", created=f.NOW, updated=f.NOW)


@pytest.fixture
def w():
    config(enable_kb="1", helpdesk_title="Desk")
    top, secret = category("Printing", 2), category("Internal", 0)
    child = category("Toner", parent=top.pk)
    return {"c": APIClient(), "top": top, "child": child, "secret": secret, "open": faq(top, "How to print", 2),
            "hidden": faq(top, "Draft", 0), "private": faq(secret, "Secret"), "sub": faq(child, "Which toner")}


def test_visitors_see_only_published_articles(w):
    c = w["c"]
    out = c.get("/api/v1/portal/kb").json()
    assert [x["name"] for x in out["categories"]] == ["Printing"]
    assert out["categories"][0]["count"] == 2 and [s["name"] for s in out["categories"][0]["subs"]] == ["Toner"]
    assert [x["id"] for x in c.get("/api/v1/portal/kb/faqs", {"q": "to"}).json()["faqs"]] == [w["open"].pk, w["sub"].pk]
    page = c.get(f"/api/v1/portal/kb/faqs/{w['open'].pk}").json()
    assert page["question"] == "How to print" and "<script" not in page["html"]
    for hidden in (w["hidden"], w["private"]):
        assert c.get(f"/api/v1/portal/kb/faqs/{hidden.pk}").status_code == 404
    assert c.get(f"/api/v1/portal/kb/categories/{w['secret'].pk}").status_code == 404
    home = c.get("/api/v1/portal").json()
    assert home["featured"][0]["articles"][0]["teaser"].startswith("Answer")
    config(restrict_kb="1")
    assert c.get("/api/v1/portal/kb").status_code == 404
    assert c.get("/api/v1/portal/session").json()["nav"]["kb"] is False


def test_pages_session_and_offline(w):
    c = w["c"]
    Content.objects.create(isactive=1, type="other", name="Όροι Χρήσης", body="<p>Terms</p>", notes="",
                           created=f.NOW, updated=f.NOW)
    session = c.get("/api/v1/portal/session").json()
    assert session["title"] == "Desk" and session["csrf"] and session["user"] is None
    slug = c.get("/api/v1/portal").json()["sidebar"]["pages"][0]["slug"]
    assert slug == "οροι-χρησης"
    assert c.get(f"/api/v1/portal/pages/{slug}").json()["html"] == "<p>Terms</p>"
    assert c.get("/api/v1/portal/pages/nothing").status_code == 404
    assert c.get("/api/v1/portal/translations").status_code == 200
    config(isonline="0")
    assert c.get("/api/v1/portal").status_code == 503 and c.get("/api/v1/portal/session").json()["offline"] is True
