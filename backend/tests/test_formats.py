from api.i18n import po
from tests import factories as f
from tests.test_mail import client
from tests.test_portal_account import config


def test_the_screens_get_the_locale_the_direction_and_the_plural_forms(db):
    config(system_language="en_US", secondary_langs="el")
    api = client(f.staff("boss", f.dept("IT"), isadmin=1, lang="el"))
    body = api.get("/api/v1/translations").json()
    assert body["locale"] == "el" and body["rtl"] is False
    assert body["plurals"]["about %s minute left"] == ["απομένει περίπου %s λεπτό", "απομένουν περίπου %s λεπτά"]


def test_the_agents_own_locale_wins_and_arabic_reads_right_to_left(db):
    config(system_language="en_US", secondary_langs="ar_SA")
    api = client(f.staff("boss", f.dept("IT"), isadmin=1, lang="ar_SA", locale="en_GB"))
    body = api.get("/api/v1/translations").json()
    assert body["locale"] == "en-GB" and body["rtl"] is True


def test_only_complete_plural_entries_are_used():
    source = 'msgid "%s file"\nmsgid_plural "%s files"\nmsgstr[0] "a"\nmsgstr[1] ""\n\nmsgid "%s tag"\nmsgid_plural "%s tags"\nmsgstr[0] "x"\nmsgstr[1] "y"\n'
    assert po.plurals(source) == {"%s tag": ["x", "y"]} and po.read(source)["%s tag"] == "x"
