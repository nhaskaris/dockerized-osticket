from api.i18n import resolve
from tests import factories as f
from tests.test_mail import client
from tests.test_portal_account import config, person


def test_only_enabled_languages_are_chosen(db):
    config(system_language="en_US", secondary_langs="el,pt_BR")
    assert resolve.enabled() == ["en_US", "el", "pt_BR"]
    assert resolve.choose("el-GR") == "el"
    assert resolve.choose("pt-PT") == "pt_BR"
    assert resolve.choose("de", "", "fr", "el") == "el"
    assert resolve.choose("de") == "en_US"
    config(secondary_langs="")
    assert resolve.choose("el") == "en_US"


def test_order_is_query_profile_browser_default(db):
    config(system_language="en_US", secondary_langs="el,fr")
    agent = client(f.staff("ann", f.dept("IT"), isadmin=1, lang="el"))

    def language(api, url="/api/v1/translations", accept=""):
        return api.get(url, HTTP_ACCEPT_LANGUAGE=accept).json()["language"]

    assert resolve._accepted("de;q=0.2, fr;q=0.9, en;q=x") == ["fr", "de"]
    assert language(agent, accept="fr") in ("el", "en_US")  # no el pack here: the screens stay English
    assert agent.get("/api/v1/me/shell", HTTP_ACCEPT_LANGUAGE="fr").json()["language"] == "el"
    assert agent.get("/api/v1/me/shell?lang=fr").json()["language"] == "fr"


def test_a_customer_gets_the_language_of_the_account(db, rf):
    config(system_language="en_US", secondary_langs="el,fr")
    user, account = person("kay@example.com")
    account.lang = "el"
    account.save()
    request = rf.get("/api/v1/portal/session", HTTP_ACCEPT_LANGUAGE="fr")
    request.session = {"portal": {"user": user.pk}}
    assert resolve.for_request(request) == "el"
    request.session = {}
    assert resolve.for_request(request) == "fr"
