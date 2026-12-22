import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from osticket.models import (
    Attachment,
    CannedResponse,
    Config,
    Faq,
    FaqCategory,
    FaqTopic,
    Filter,
    FilterAction,
    HelpTopic,
    Translation,
)
from tests import factories as f
from tests.test_api_ticket_more import login, role

pytestmark = pytest.mark.django_db

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


@pytest.fixture
def w():
    for key, value in (("system_language", "en_US"), ("secondary_langs", "el"), ("max_file_size", "1048576")):
        Config.objects.create(namespace="core", key=key, value=value, updated=f.NOW)
    support, sales = f.dept("Support"), f.dept("Sales")
    boss = f.staff("boss", support, role=role({"canned.manage": 1}), permissions=json.dumps({"faq.manage": 1}))
    reader = f.staff("reader", sales, role=role({}))
    return dict(support=support, sales=sales, boss=boss, reader=reader)


def upload(c, name, data, kind):
    r = c.post("/api/v1/uploads", {"file": SimpleUploadedFile(name, data, kind)}, format="multipart")
    assert r.status_code == 201, r.content
    return r.json()["results"][0]["token"]


def category(c, name="Printers", **extra):
    r = c.post("/api/v1/kb/categories", {"name": name, "description": "<p>About</p>", "visibility": 1, **extra}, format="json")
    assert r.status_code == 201, r.content
    return r.json()["values"]["id"]


def article(c, cat, question="How to print?", **extra):
    return c.post("/api/v1/kb/faqs", {"question": question, "answer": "<p>Press the button</p>", "category": cat,
                                      "visibility": 1, **extra}, format="json")


def topic(name, dept=None, public=1):
    return HelpTopic.objects.create(topic=name, ispublic=public, noautoresp=0, flags=2, status=None, priority=None, dept=dept,
                                    staff=None, team=None, sla=None, page=None, sequence=None, sort=0, not_selectable=0,
                                    topic_pid=None, created=f.NOW, updated=f.NOW)


def test_only_managers_write_but_everyone_reads(w):
    boss, reader = login(w["boss"]), login(w["reader"])
    cat = category(boss)
    faq = article(boss, cat).json()["id"]
    assert reader.post("/api/v1/kb/categories", {"name": "Nope"}, format="json").status_code == 403
    assert reader.patch(f"/api/v1/kb/faqs/{faq}", {"visibility": 0}, format="json").status_code == 403
    assert reader.delete(f"/api/v1/kb/faqs/{faq}").status_code == 403
    assert reader.get(f"/api/v1/kb/faqs/{faq}").json()["published"] is True
    home = reader.get("/api/v1/kb").json()
    assert home["mode"] == "home" and home["categories"][0]["top"][0]["question"] == "How to print?"
    assert reader.get("/api/v1/kb?q=button").json()["articles"][0]["id"] == faq


def test_categories_nest_one_level_and_take_their_articles_with_them(w):
    c = login(w["boss"])
    top = category(c)
    child = category(c, "Laser", parent=top)
    assert c.post("/api/v1/kb/categories", {"name": "Deep", "description": "d", "parent": child}, format="json").status_code == 422
    assert c.post("/api/v1/kb/categories", {"name": "printers", "description": "d"}, format="json").status_code == 422
    article(c, top)
    other = article(c, child, "Toner?").json()["id"]
    page = c.get(f"/api/v1/kb?category={top}").json()
    assert page["category"]["articles"] == 2 and page["category"]["children"][0]["full_name"] == "Printers / Laser"
    assert c.delete(f"/api/v1/kb/categories/{top}").status_code == 204
    assert FaqCategory.objects.get().category_pid_id is None
    assert [a.pk for a in Faq.objects.all()] == [other]


def test_an_article_keeps_pictures_files_topics_and_translations(w):
    c = login(w["boss"])
    cat = category(c)
    picture = upload(c, "dot.png", PNG, "image/png")
    paper = upload(c, "manual.pdf", b"%PDF-1.4 x", "application/pdf")
    key = picture.partition(".")[2]
    t = topic("Hardware")
    r = article(c, cat, answer=f'<p>See <img src="cid:{key}"><script>x()</script></p>', new_files=[picture, paper],
                topics=[t.pk], translations={"el": {"question": "Πώς;", "answer": "<p>Έτσι</p>"}})
    assert r.status_code == 201, r.content
    body = r.json()
    assert "<script" not in body["answer"] and f"/api/v1/kb/faqs/{body['id']}/attachments/" in body["answer"]
    assert [a["name"] for a in body["attachments"]] == ["manual.pdf"]
    assert FaqTopic.objects.get().topic_id == t.pk
    assert c.get(f"/api/v1/kb/faqs/{body['id']}?lang=el").json()["question"] == "Πώς;"
    assert Translation.objects.get().flags & 8

    form = c.get(f"/api/v1/kb/faqs/form?id={body['id']}").json()["values"]
    r = c.patch(f"/api/v1/kb/faqs/{body['id']}", {"answer": form["answer"]}, format="json")
    assert r.status_code == 200, r.content
    assert f"cid:{key}" in Faq.objects.get().answer and Attachment.objects.count() == 2
    assert c.get(body["attachments"][0]["url"]).content.startswith(b"%PDF")
    assert c.get(f"/api/v1/kb/faqs/{body['id']}/print").content.startswith(b"%PDF")
    r = c.patch(f"/api/v1/kb/faqs/{body['id']}", {"answer": "<p>Plain</p>", "keep_files": []}, format="json")
    assert r.json()["attachments"] == [] and not Attachment.objects.exists()
    assert article(c, cat).status_code == 422


def test_articles_of_closed_help_topics_are_not_listed(w):
    boss, reader = login(w["boss"]), login(w["reader"])
    cat = category(boss)
    article(boss, cat, topics=[topic("Secret", w["support"], public=0).pk])
    assert reader.get(f"/api/v1/kb?category={cat}").json()["articles"] == []
    assert len(boss.get(f"/api/v1/kb?category={cat}").json()["articles"]) == 1


def test_canned_responses_belong_to_departments(w):
    c = login(w["boss"])
    assert login(w["reader"]).get("/api/v1/canned-responses").status_code == 403
    r = c.post("/api/v1/canned-responses", {"title": "Thanks", "response": "<p>Thank you</p>", "department": w["support"].pk},
               format="json")
    assert r.status_code == 201, r.content
    pk = r.json()["values"]["id"]
    assert c.post("/api/v1/canned-responses", {"title": "thanks", "response": "x"}, format="json").status_code == 422
    assert c.post("/api/v1/canned-responses", {"title": "Other", "response": "x", "department": w["sales"].pk},
                  format="json").status_code == 403
    assert c.get("/api/v1/canned-responses").json()["results"][0]["department"] == "Support"
    rule = Filter.objects.create(execorder=1, isactive=1, flags=0, status=0, match_all_rules=0, stop_onmatch=0, target="Any",
                                 email=None, name="f", notes="", created=f.NOW, updated=f.NOW)
    FilterAction.objects.create(filter=rule, sort=1, type="canned", configuration=json.dumps({"canned_id": pk}), updated=f.NOW)
    r = c.post("/api/v1/canned-responses/bulk", {"ids": [pk], "action": "delete"}, format="json").json()
    assert r["done"] == [] and r["failed"][0]["id"] == pk
    assert c.post("/api/v1/canned-responses/bulk", {"ids": [pk], "action": "disable"}, format="json").json()["done"] == [pk]
    FilterAction.objects.all().delete()
    assert c.delete(f"/api/v1/canned-responses/{pk}").status_code == 204
    assert not CannedResponse.objects.exists()
