import pytest

from api import install

GOOD = {"OST_USERNAME": "firstagent", "OST_PASSWD": "correct-horse-battery-9", "OST_EMAIL": "help@uni.test",
        "OST_ADMIN_EMAIL": "boss@uni.test", "OST_TIMEZONE": "Europe/Athens", "OST_HELPDESK_URL": "https://help.uni.test/support"}


@pytest.fixture(autouse=True)
def salt(monkeypatch):
    monkeypatch.setattr(install, "secret_salt", lambda: "salt")


def test_settings_from_the_environment():
    values = install.settings_from(GOOD)
    assert values["url"] == "https://help.uni.test/support/"
    assert values["name"] == "osTicket Support"


@pytest.mark.parametrize("change, word", [
    ({"OST_USERNAME": "admin"}, "OST_USERNAME"),
    ({"OST_PASSWD": "short"}, "OST_PASSWD"),
    ({"OST_ADMIN_EMAIL": "help@uni.test"}, "OST_ADMIN_EMAIL"),
    ({"OST_TIMEZONE": "Athens"}, "OST_TIMEZONE"),
    ({"OST_HELPDESK_URL": "help.uni.test"}, "OST_HELPDESK_URL"),
])
def test_wrong_settings_are_named(change, word):
    with pytest.raises(install.InstallError, match=word):
        install.settings_from(GOOD | change)


def test_the_seed_takes_the_prefix_and_holds_no_password(settings):
    settings.OST_TABLE_PREFIX = "x_"
    statements = install.statements()
    assert all("%TABLE_PREFIX%" not in s and "$2a$" not in s and "$argon2" not in s for s in statements)
    assert sum(s.startswith("CREATE TABLE `x_") for s in statements) == 74


def test_an_installed_database_is_left_alone(monkeypatch):
    monkeypatch.setattr(install, "installed", lambda: True)
    monkeypatch.setattr(install, "load", lambda: pytest.fail("loaded"))
    assert install.install(GOOD) is False


def test_foreign_tables_stop_the_install_but_the_audit_table_does_not(monkeypatch):
    loaded = []
    monkeypatch.setattr(install, "installed", lambda: False)
    monkeypatch.setattr(install, "load", lambda: loaded.append(True))
    monkeypatch.setattr(install, "personalise", lambda values: None)
    monkeypatch.setattr(install, "tables", lambda: ["ost_ticket", "ost_audit"])
    with pytest.raises(install.InstallError, match="1 tables"):
        install.install(GOOD)
    monkeypatch.setattr(install, "tables", lambda: ["ost_audit"])
    assert install.install(GOOD) is True and loaded
