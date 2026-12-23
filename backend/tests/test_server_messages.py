from api.i18n import current
from tests import factories as f
from tests.test_mail import client
from tests.test_portal_account import config

GREEK = {"HTTP_ACCEPT_LANGUAGE": "el"}


def test_errors_come_in_the_language_of_the_agent(db):
    config(system_language="en_US", secondary_langs="el")
    api = client(f.staff("boss", f.dept("IT"), isadmin=1, lang="el"))
    gone = api.get("/api/v1/sequences/999999").json()
    assert (gone["title"], gone["detail"]) == ("Δεν βρέθηκε", "Άγνωστη ή μη έγκυρη ακολουθία")
    bad = api.post("/api/v1/sequences", {}, format="json").json()
    assert bad["errors"]["name"][0].startswith("Απαιτείται όνομα") and bad["detail"].startswith("Απαιτείται όνομα")
    # Django REST framework's own messages
    wrong = api.post("/api/v1/sequences", {"name": "x", "next": "abc"}, format="json").json()
    assert wrong["errors"]["next"] == ["Ένας έγκυρος ακέραιος είναι απαραίτητος."]


def test_messages_stay_english_without_the_language(db):
    api = client(f.staff("boss", f.dept("IT"), isadmin=1))
    assert api.get("/api/v1/sequences/999999", **GREEK).json()["detail"] == "Unknown or invalid sequence"
    assert current.tr("Name already exists") == "Name already exists"
    assert current.say("No ticket #%s", 5) == "No ticket #5"


def test_a_visitor_of_the_portal_gets_them_too(db):
    config(system_language="en_US", secondary_langs="el")
    api = client(f.staff("x", f.dept("X")))
    assert api.get("/api/v1/portal/pages/nothing", **GREEK).json()["detail"] != "Page Not Found"
