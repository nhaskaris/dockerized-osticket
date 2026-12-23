import pytest

from api.content_i18n import tag
from api.kb_files import encode
from api.mail import system
from osticket.models import Content, Department, EmailTemplate, EmailTemplateGroup, Translation, UserAccount
from tests import factories as f
from tests.test_mail import client, mailworld  # noqa: F401 - a fixture
from tests.test_portal_account import config

pytestmark = pytest.mark.django_db


def greek(w, dept_name="Υποστήριξη"):
    config(system_language="en_US", secondary_langs="el")
    group = EmailTemplateGroup.objects.create(isactive=1, name="el", lang="el", created=f.NOW, updated=f.NOW)
    EmailTemplate.objects.create(tpl=group, code_name="ticket.reply", subject="Απ: %{ticket.subject}",
                                 body="Γεια σας %{recipient.name.first}, %{ticket.dept.name}: %{response}", created=f.NOW, updated=f.NOW)
    dept = Department.objects.get(pk=w["support"].pk)
    Translation.objects.create(type="phrase", object_hash=tag("dept.name", dept.pk), lang="el", text=dept_name,
                               agent_id=0, flags=0, updated=f.NOW)


def account(user, lang):
    UserAccount.objects.create(user=user, status=1, lang=lang, registered=f.NOW)


def reply(w):
    r = client(w["ann"]).post(f"/api/v1/tickets/{w['t'].pk}/entries", {"type": "response", "body": "Done"}, format="json")
    assert r.status_code == 201, r.content
    message = w["sent"][-1][0]
    return message["Subject"], message.get_body(("plain",)).get_content()


def test_the_recipient_reads_their_own_language(mailworld):  # noqa: F811
    greek(mailworld)
    account(mailworld["t"].user, "el")
    subject, body = reply(mailworld)
    assert subject == "Απ: Printer is on fire" and "Γεια σας Karen, Υποστήριξη" in body


def test_without_a_saved_language_the_department_set_is_used(mailworld):  # noqa: F811
    greek(mailworld)
    subject, body = reply(mailworld)
    assert subject.startswith("Re: ") and "Dear Karen" in body


def test_without_a_set_in_the_language_the_department_set_is_used(mailworld):  # noqa: F811
    config(system_language="en_US", secondary_langs="el")
    account(mailworld["t"].user, "el")
    assert reply(mailworld)[0].startswith("Re: ")


def test_a_system_mail_uses_the_translation_of_its_page(mailworld):  # noqa: F811
    config(system_language="en_US", secondary_langs="el")
    page = Content.objects.create(type="pwreset-staff", name="Reset", body="Hello", isactive=1,
                                  notes="", created=f.NOW, updated=f.NOW)
    Translation.objects.create(type="article", object_hash=tag("page.name:body", page.pk), lang="el", revision=1, flags=1,
                               text=encode({"name": "Επαναφορά", "body": "Γεια"}), agent_id=0, updated=f.NOW)
    agent = f.staff("eleni", mailworld["support"], lang="el")
    assert system.send_template(agent, "pwreset-staff", {})
    assert mailworld["sent"][-1][0]["Subject"] == "Επαναφορά"
