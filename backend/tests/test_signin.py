import json
import re
import struct
import time
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from api import signin, throttle, translations, twofa
from osticket.models import Config, Content
from tests import factories as f
from tests.test_mail import mailworld  # noqa: F401

pytestmark = pytest.mark.django_db
URL = "/api/v1/auth/sessions"
SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(signin, "DELAY", (0, 0))


def csrf(c):
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    return c


def anonymous():
    return csrf(APIClient(enforce_csrf_checks=True))


def set_config(namespace, key, value):
    Config.objects.update_or_create(namespace=namespace, key=key, defaults={"value": value, "updated": timezone.now()})


def templates():
    Content.objects.create(isactive=1, type="email2fa-staff", name="Your code", body="Hi %{staff.name.first}, code: %{otp} at %{url}",
                           notes="", created=f.NOW, updated=f.NOW)
    Content.objects.create(isactive=1, type="pwreset-staff", name="Password reset", body="Hi %{staff.name.first}: %{reset_link}",
                           notes="", created=f.NOW, updated=f.NOW)


@pytest.fixture
def world(mailworld):  # noqa: F811
    templates()
    agent = f.staff("sam", mailworld["support"], firstname="Sam", email="sam@example.com")
    return {**mailworld, "sam": agent}


def code_from(world):
    return re.search(r"code: (\d{6})", world["sent"][-1][0].get_body(("plain",)).get_content()).group(1)


def sign_in(c, user="sam", password=f.PASSWORD):
    return c.post(URL, {"username": user, "password": password}, format="json")


def email_2fa(staff):
    set_config(f"staff.{staff.pk}", "default_2fa", twofa.EMAIL)
    set_config(f"staff.{staff.pk}", twofa.EMAIL, '{"config":{"email":"sam@example.com"}}')


def app_2fa(staff):
    set_config(f"staff.{staff.pk}", "default_2fa", twofa.APP)
    set_config(f"staff.{staff.pk}", twofa.APP, json.dumps({"config": {"key": SECRET, "external2fa": True}}))


# ---- two-factor -------------------------------------------------------------------------------------------------

def test_the_totp_matches_the_rfc_6238_test_vector():
    assert twofa.totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59 // 30)[-6:] == "287082"  # 94287082 in the RFC, 6 digits
    assert twofa.totp_valid(SECRET, twofa.totp(SECRET, 1000), now=1000 * 30 + 5)
    assert twofa.totp_valid(SECRET, twofa.totp(SECRET, 999), now=1000 * 30 + 5)  # one step late is accepted
    assert not twofa.totp_valid(SECRET, twofa.totp(SECRET, 990), now=1000 * 30 + 5)
    assert not twofa.totp_valid("", "123456") and not twofa.totp_valid("not base32!!", "123456")


def test_an_email_code_finishes_the_sign_in(world):
    email_2fa(world["sam"])
    c = anonymous()
    r = sign_in(c)
    assert r.status_code == 202 and r.json()["method"] == "email" and r.json()["expires_in"] == 360
    assert len(world["sent"]) == 1 and world["sent"][0][1] == ["sam@example.com"]
    code = code_from(world)
    assert all(code not in morsel.value for morsel in c.cookies.values())  # the cookie never carries the code
    csrf(c).credentials(HTTP_X_CSRFTOKEN=r.json()["csrf_token"])
    assert c.get("/api/v1/me").status_code == 401  # not signed in yet
    wrong = c.post("/api/v1/auth/sessions/two-factor", {"token": "000000" if code != "000000" else "111111"}, format="json")
    assert wrong.status_code == 401 and wrong.json()["type"].endswith("/invalid-code")
    ok = c.post("/api/v1/auth/sessions/two-factor", {"token": code}, format="json")
    assert ok.status_code == 201 and ok.json()["username"] == "sam"
    csrf(c)
    assert c.get("/api/v1/me").status_code == 200


def test_an_authenticator_code_finishes_the_sign_in(world):
    app_2fa(world["sam"])
    c = anonymous()
    r = sign_in(c)
    assert r.status_code == 202 and r.json()["method"] == "authenticator" and world["sent"] == []
    csrf(c)
    now = int(time.time() // 30)
    bad = c.post("/api/v1/auth/sessions/two-factor", {"token": "12345" + str((int(twofa.totp(SECRET, now)[-1]) + 1) % 10)}, format="json")
    assert bad.status_code == 401
    ok = c.post("/api/v1/auth/sessions/two-factor", {"token": twofa.totp(SECRET, now)}, format="json")
    assert ok.status_code == 201


def test_three_wrong_codes_end_the_attempt_even_for_the_right_one(world):
    app_2fa(world["sam"])
    c = anonymous()
    sign_in(c)
    csrf(c)
    for _ in range(3):
        assert c.post("/api/v1/auth/sessions/two-factor", {"token": "000000"}, format="json").status_code == 401
    right = c.post("/api/v1/auth/sessions/two-factor", {"token": twofa.totp(SECRET, int(time.time() // 30))}, format="json")
    assert right.status_code == 401 and right.json()["type"].endswith("/two-factor-expired")
    assert csrf(c).post("/api/v1/auth/sessions/two-factor", {"token": "000000"}, format="json").json()["type"].endswith("/authentication-required")


def test_wrong_codes_are_counted_in_the_database_not_the_cookie(world):
    app_2fa(world["sam"])
    for _ in range(6):  # a fresh sign-in each time resets the cookie's own count, the database count stays
        c = anonymous()
        r = sign_in(c)
        if r.status_code != 202:
            break
        csrf(c)
        c.post("/api/v1/auth/sessions/two-factor", {"token": "000000"}, format="json")
    assert r.status_code == 429 or c.post("/api/v1/auth/sessions/two-factor", {"token": "000000"}, format="json").status_code == 429


def test_the_code_expires(world, monkeypatch):
    app_2fa(world["sam"])
    c = anonymous()
    sign_in(c)
    csrf(c)
    monkeypatch.setattr(twofa, "LIFETIME", -1)
    r = c.post("/api/v1/auth/sessions/two-factor", {"token": twofa.totp(SECRET, int(time.time() // 30))}, format="json")
    assert r.status_code == 401 and r.json()["type"].endswith("/two-factor-expired")


def test_there_is_nothing_to_finish_without_a_password_step(world):
    r = anonymous().post("/api/v1/auth/sessions/two-factor", {"token": "123456"}, format="json")
    assert r.status_code == 401
    assert anonymous().post("/api/v1/auth/sessions/two-factor", {"token": "abc"}, format="json").status_code == 422


def test_an_unknown_method_is_refused_and_an_unfinished_one_is_set_up_first(world):
    sam = world["sam"]
    set_config(f"staff.{sam.pk}", "default_2fa", "2fa-sms")
    assert sign_in(anonymous()).status_code == 403
    set_config(f"staff.{sam.pk}", "default_2fa", "auth.agent")  # chosen, never set up: only setting it up is allowed
    c = anonymous()
    assert sign_in(c).status_code == 201 and c.get("/api/v1/me").json()["two_factor"]["setup_required"] is True
    assert c.get("/api/v1/tickets").status_code == 403
    set_config(f"staff.{sam.pk}", "default_2fa", "")
    assert sign_in(anonymous()).status_code == 201


def test_no_code_is_pending_when_the_mail_cannot_be_sent(world):
    email_2fa(world["sam"])
    Content.objects.filter(type="email2fa-staff").delete()
    c = anonymous()
    assert sign_in(c).status_code == 503 and world["sent"] == []
    assert c.get("/api/v1/me").status_code == 401


# ---- forgotten password -----------------------------------------------------------------------------------------

def test_a_reset_link_is_mailed_and_sets_a_new_password(world):
    c = anonymous()
    assert c.post("/api/v1/auth/password-resets", {"username": "sam"}, format="json").status_code == 202
    message, recipients, _ = world["sent"][-1]
    assert recipients == ["sam@example.com"]
    token = re.search(r"token=([A-Za-z0-9]{48})", message.get_body(("plain",)).get_content()).group(1)
    assert "http://help.test/scp/pwreset.php?token=" in message.get_body(("plain",)).get_content()
    row = Config.objects.get(namespace="pwreset", key=token)
    assert row.value == str(world["sam"].pk)

    weak = c.put(f"/api/v1/auth/password-resets/{token}", {"username": "sam", "new_password": "123"}, format="json")
    assert weak.status_code == 422 and "new_password" in weak.json().get("errors", weak.json())
    wrong_user = c.put(f"/api/v1/auth/password-resets/{token}", {"username": "ann", "new_password": "a long new passphrase 42"}, format="json")
    assert wrong_user.status_code == 400
    done = c.put(f"/api/v1/auth/password-resets/{token}", {"username": "sam@example.com", "new_password": "a long new passphrase 42"}, format="json")
    assert done.status_code == 204
    assert not Config.objects.filter(namespace="pwreset", key=token).exists()  # one use
    assert sign_in(anonymous(), "sam").status_code == 401
    assert sign_in(anonymous(), "sam", "a long new passphrase 42").status_code == 201
    again = c.put(f"/api/v1/auth/password-resets/{token}", {"username": "sam", "new_password": "another long passphrase 43"}, format="json")
    assert again.status_code == 400


def test_a_reset_for_nobody_looks_the_same_and_sends_nothing(world):
    c = anonymous()
    for name in ("nobody", "sam@elsewhere.org"):
        r = c.post("/api/v1/auth/password-resets", {"username": name}, format="json")
        assert r.status_code == 202 and r.json() == {"status": "sent"}
    world["sam"].isactive = False
    world["sam"].save()
    assert c.post("/api/v1/auth/password-resets", {"username": "sam"}, format="json").status_code == 202
    ext = f.staff("ldap", world["support"], backend="ldap.agent")
    assert c.post("/api/v1/auth/password-resets", {"username": ext.username}, format="json").status_code == 202
    assert world["sent"] == [] and not Config.objects.filter(namespace="pwreset").exists()


def test_resets_can_be_switched_off(world):
    set_config("core", "allow_pw_reset", "0")
    c = anonymous()
    assert c.post("/api/v1/auth/password-resets", {"username": "sam"}, format="json").status_code == 403
    assert c.put("/api/v1/auth/password-resets/x", {"username": "sam", "new_password": "a long new passphrase 42"}, format="json").status_code in (400, 403)


def test_an_old_token_does_not_work(world):
    set_config("core", "pw_reset_window", "30")
    Config.objects.create(namespace="pwreset", key="T" * 48, value=str(world["sam"].pk), updated=timezone.now() - timedelta(minutes=31))
    r = anonymous().put(f"/api/v1/auth/password-resets/{'T' * 48}", {"username": "sam", "new_password": "a long new passphrase 42"}, format="json")
    assert r.status_code == 400 and sign_in(anonymous()).status_code == 201


def test_too_many_reset_requests_are_refused(world):
    c = anonymous()
    codes = [c.post("/api/v1/auth/password-resets", {"username": "sam"}, format="json").status_code for _ in range(8)]
    assert codes[0] == 202 and 429 in codes
    maximum, _ = throttle.settings_from_admin()
    assert codes.count(202) <= maximum + 1


def test_guessing_tokens_is_throttled(world):
    c = anonymous()
    codes = [c.put(f"/api/v1/auth/password-resets/guess{n}", {"username": "sam", "new_password": "a long new passphrase 42"}, format="json").status_code
             for n in range(8)]
    assert codes[0] == 400 and 429 in codes


# ---- translations -----------------------------------------------------------------------------------------------

def make_phar(catalogue: dict[str, str]) -> bytes:
    def quote(text: str) -> str:
        return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"

    body = ("<?php return array (\n  '' => 'Language: el_GR\n',\n" + "".join(f"  {quote(k)} => {quote(v)},\n" for k, v in catalogue.items())
            + ");\n").encode()
    files = [("MANIFEST.php", b"<?php return array();"), ("LC_MESSAGES/messages.mo.php", body)]
    entries = b"".join(struct.pack("<I", len(n)) + n.encode() + struct.pack("<IIIIII", len(d), 0, len(d), 0, 0x1B6, 0) for n, d in files)
    manifest = struct.pack("<IHI", len(files), 0x1100, 0) + struct.pack("<I", 0) + struct.pack("<I", 0) + entries
    return b"<?php Phar::mapPhar(); __HALT_COMPILER(); ?>\r\n" + struct.pack("<I", len(manifest)) + manifest + b"".join(d for _, d in files)


@pytest.fixture
def packs(db, tmp_path, settings):
    set_config("core", "secondary_langs", "el,pt_BR")
    settings.OST_LANGUAGES_DIR = str(tmp_path)
    settings.OST_STRINGS_FILE = ""
    (tmp_path / "el.phar").write_bytes(make_phar({"View all": "Προβολή όλων", "It's": "Είναι", "Same": "Same", "Back\\slash": "Πίσω"}))
    (tmp_path / "pt_BR.phar").write_bytes(make_phar({"View all": "Ver tudo"}))
    return tmp_path


def test_a_language_pack_is_read_without_php(packs):
    r = anonymous().get("/api/v1/translations?lang=el")
    assert r.status_code == 200 and r.json()["language"] == "el"
    assert r.json()["strings"] == {"View all": "Προβολή όλων", "It's": "Είναι", "Back\\slash": "Πίσω"}  # untranslated ones are left out


def test_the_language_comes_from_the_query_the_agent_or_the_browser(packs, world):
    c = APIClient()
    assert c.get("/api/v1/translations", HTTP_ACCEPT_LANGUAGE="de, pt-BR;q=0.8").json()["language"] == "pt_BR"
    assert c.get("/api/v1/translations", HTTP_ACCEPT_LANGUAGE="pt-PT").json()["language"] == "pt_BR"  # same language
    assert c.get("/api/v1/translations", HTTP_ACCEPT_LANGUAGE="de").json()["strings"] == {}  # not enabled: the default
    assert c.get("/api/v1/translations?lang=pt_BR").json()["strings"] == {"View all": "Ver tudo"}
    set_config("core", "system_language", "el")
    assert c.get("/api/v1/translations").json()["language"] == "el"
    world["sam"].lang = "pt_BR"
    world["sam"].save()
    signed = csrf(APIClient(enforce_csrf_checks=True))
    sign_in(signed)
    assert signed.get("/api/v1/translations").json()["strings"] == {"View all": "Ver tudo"}


def test_english_and_unknown_languages_need_no_texts(packs):
    c = APIClient()
    assert c.get("/api/v1/translations?lang=en_US").json() == {"language": "en_US", "strings": {}}
    assert c.get("/api/v1/translations?lang=xx").json() == {"language": "en_US", "strings": {}}
    assert c.get("/api/v1/translations?lang=../../etc/passwd").json()["language"] in ("en_US", "el")  # not a path


def test_only_the_texts_the_screens_use_are_sent_when_the_list_exists(packs, settings, tmp_path):
    listing = tmp_path / "strings.json"
    listing.write_text('["View all", "Not in the pack"]')
    settings.OST_STRINGS_FILE = str(listing)
    assert APIClient().get("/api/v1/translations?lang=el").json()["strings"] == {"View all": "Προβολή όλων"}


REAL = Path(__file__).resolve().parents[2] / "languages" / "el.phar"


@pytest.mark.skipif(not REAL.is_file(), reason="the real Greek pack is not in the checkout")
def test_the_real_greek_pack_of_the_repository_reads(db, settings):
    set_config("core", "secondary_langs", "el")
    settings.OST_LANGUAGES_DIR = str(REAL.parent)
    settings.OST_STRINGS_FILE = ""
    strings = APIClient().get("/api/v1/translations?lang=el").json()["strings"]
    assert len(strings) > 1000 and strings["View all"] == "Προβολή όλων"
    assert translations.pack_for("el_GR") == REAL


# ---- setting two-factor up, changing it, resetting it ---------------------------------------------------------------

ME2FA = "/api/v1/me/two-factor"


def signed_in(world):
    c = anonymous()
    assert sign_in(c).status_code == 201
    return csrf(c)


def test_a_required_second_factor_limits_a_new_session_to_setting_it_up(world, settings):
    settings.REQUIRE_AGENT_2FA = True
    c = anonymous()
    r = sign_in(c)
    assert r.status_code == 201 and r.json()["two_factor"] == {"enabled": False, "setup_required": True}
    csrf(c)
    blocked = c.get("/api/v1/tickets")
    assert blocked.status_code == 403 and blocked.json()["type"].endswith("/two-factor-setup-required")
    assert c.get("/api/v1/me").status_code == 200 and c.get(ME2FA).json()["setup_required"] is True
    assert c.get("/api/v1/translations").status_code == 200


def test_the_authenticator_is_set_up_with_the_password_and_a_right_code(world, settings):
    settings.REQUIRE_AGENT_2FA = True
    c = csrf_client = anonymous()
    sign_in(c)
    csrf(c)
    assert c.post(ME2FA, {"method": "authenticator", "password": "wrong"}, format="json").status_code == 422
    started = c.post(ME2FA, {"method": "authenticator", "password": f.PASSWORD}, format="json")
    assert started.status_code == 201
    secret = started.json()["secret"]
    assert started.json()["otpauth_uri"].startswith("otpauth://totp/") and f"secret={secret}" in started.json()["otpauth_uri"]
    assert not Config.objects.filter(namespace=f"staff.{world['sam'].pk}", key="default_2fa").exists()  # nothing saved yet
    assert c.put(ME2FA, {"code": "000000"}, format="json").status_code == 401
    done = c.put(ME2FA, {"code": twofa.totp(secret, int(time.time() // 30))}, format="json")
    assert done.status_code == 200 and done.json()["method"] == "authenticator" and done.json()["setup_required"] is False
    assert csrf_client.get("/api/v1/tickets").status_code == 200  # this session carries on
    # the next sign-in asks for the code
    assert sign_in(anonymous()).status_code == 202


def test_the_email_method_mails_a_code_that_confirms_it(world, settings):
    c = signed_in(world)
    started = c.post(ME2FA, {"method": "email", "password": f.PASSWORD}, format="json")
    assert started.status_code == 201 and started.json()["sent_to"] == "s**@example.com"
    assert c.put(ME2FA, {"code": code_from(world)}, format="json").json()["method"] == "email"
    assert Config.objects.get(namespace=f"staff.{world['sam'].pk}", key="default_2fa").value == twofa.EMAIL


def test_three_wrong_codes_end_the_setup(world):
    c = signed_in(world)
    secret = c.post(ME2FA, {"method": "authenticator", "password": f.PASSWORD}, format="json").json()["secret"]
    for _ in range(3):
        assert c.put(ME2FA, {"code": "000000"}, format="json").status_code == 401
    right = c.put(ME2FA, {"code": twofa.totp(secret, int(time.time() // 30))}, format="json")
    assert right.status_code == 409 and right.json()["type"].endswith("/two-factor-expired")


def test_changing_the_second_factor_ends_the_other_sessions(world):
    other, mine = signed_in(world), signed_in(world)
    secret = mine.post(ME2FA, {"method": "authenticator", "password": f.PASSWORD}, format="json").json()["secret"]
    mine.put(ME2FA, {"code": twofa.totp(secret, int(time.time() // 30))}, format="json")
    assert mine.get("/api/v1/me").status_code == 200 and other.get("/api/v1/me").status_code == 401


def test_it_can_be_turned_off_only_where_it_is_not_required(world, settings):
    app_2fa(world["sam"])
    c = anonymous()
    sign_in(c)
    csrf(c)
    c.post("/api/v1/auth/sessions/two-factor", {"token": twofa.totp(SECRET, int(time.time() // 30))}, format="json")
    csrf(c)  # the token changes when the sign-in completes
    settings.REQUIRE_AGENT_2FA = True
    refused = c.delete(ME2FA, {"password": f.PASSWORD}, format="json")
    assert refused.status_code == 403 and refused.json()["type"].endswith("/two-factor-required")
    settings.REQUIRE_AGENT_2FA = False
    assert c.delete(ME2FA, {"password": "nope"}, format="json").status_code == 422
    assert c.delete(ME2FA, {"password": f.PASSWORD}, format="json").status_code == 204
    assert not Config.objects.filter(namespace=f"staff.{world['sam'].pk}", key__in=["default_2fa", twofa.APP]).exists()
    assert c.get("/api/v1/me").status_code == 200  # the session that did it stays


def test_an_administrator_resets_an_agents_second_factor(world):
    app_2fa(world["sam"])
    boss = f.staff("boss", world["support"], isadmin=1)
    c = anonymous()
    c.post(URL, {"username": "boss", "password": f.PASSWORD}, format="json")
    csrf(c)
    assert c.delete(f"/api/v1/agents/{world['sam'].pk}/two-factor").status_code == 204
    assert sign_in(anonymous()).status_code == 201  # nothing asked any more (and not required in this test)
    assert c.delete("/api/v1/agents/99999/two-factor").status_code == 404
    plain = signed_in(world)
    assert plain.delete(f"/api/v1/agents/{boss.pk}/two-factor").status_code == 403


def test_the_command_switches_the_admin_setting_and_resets_an_agent(world):
    from io import StringIO

    from django.core.management import call_command
    out = StringIO()
    call_command("two_factor", "require", "on", stdout=out)
    assert Config.objects.get(namespace="core", key="require_agent_2fa").value == "1" and twofa.required()
    call_command("two_factor", "require", "off", stdout=out)
    assert not twofa.required()
    app_2fa(world["sam"])
    call_command("two_factor", "reset", "sam", stdout=out)
    call_command("two_factor", "status", stdout=out)
    assert not twofa.configured(world["sam"]) and "sam" in out.getvalue()


# ---- a forced password change, and the language switcher --------------------------------------------------------------

def test_an_agent_who_must_change_the_password_may_only_do_that(world):
    from osticket.models import Staff
    Staff.objects.filter(pk=world["sam"].pk).update(change_passwd=True)
    c = anonymous()
    r = sign_in(c)
    assert r.status_code == 201
    csrf(c)
    assert c.get("/api/v1/me").json()["password_change_required"] is True
    blocked = c.get("/api/v1/tickets")
    assert blocked.status_code == 403 and blocked.json()["type"].endswith("/password-change-required")
    assert c.get(ME2FA).status_code == 403  # setting 2FA up waits until the password is changed
    wrong = c.put("/api/v1/me/password", {"current_password": "nope", "new_password": "a long new passphrase 42"}, format="json")
    assert wrong.status_code == 422
    done = c.put("/api/v1/me/password", {"current_password": f.PASSWORD, "new_password": "a long new passphrase 42"}, format="json")
    assert done.status_code == 204
    assert c.get("/api/v1/me").json()["password_change_required"] is False
    assert c.get("/api/v1/tickets").status_code == 200  # this session goes on
    assert Staff.objects.get(pk=world["sam"].pk).change_passwd is False
    assert sign_in(anonymous(), "sam", "a long new passphrase 42").status_code == 201


def test_the_forced_change_also_applies_after_the_second_factor(world):
    from osticket.models import Staff
    app_2fa(world["sam"])
    Staff.objects.filter(pk=world["sam"].pk).update(change_passwd=True)
    c = anonymous()
    assert sign_in(c).status_code == 202
    csrf(c)
    assert c.post("/api/v1/auth/sessions/two-factor", {"token": twofa.totp(SECRET, int(time.time() // 30))}, format="json").status_code == 201
    csrf(c)
    assert c.get("/api/v1/tickets").status_code == 403


def test_the_language_can_be_changed_to_one_the_help_desk_offers(world):
    from osticket.models import Staff
    set_config("core", "system_language", "en_US")
    set_config("core", "secondary_langs", "el")
    c = signed_in(world)
    assert c.patch("/api/v1/me", {"language": "fr"}, format="json").status_code == 422
    r = c.patch("/api/v1/me", {"language": "el"}, format="json")
    assert r.status_code == 200 and r.json()["language"] == "el"
    assert Staff.objects.get(pk=world["sam"].pk).lang == "el"
    assert c.patch("/api/v1/me", {}, format="json").status_code == 422


def test_the_handoff_names_the_signed_in_agent_only_when_nothing_is_pending(world, settings):
    from osticket.models import Staff
    c = anonymous()
    assert c.get("/api/v1/auth/handoff").status_code == 401
    sign_in(c)
    assert c.get("/api/v1/auth/handoff").json() == {"staff_id": world["sam"].pk, "username": "sam", "bot_checked": False}
    Staff.objects.filter(pk=world["sam"].pk).update(change_passwd=True)
    c2 = anonymous()
    sign_in(c2)
    assert c2.get("/api/v1/auth/handoff").status_code == 403  # the password must be changed first
    # an agent still to set up two-factor
    Staff.objects.filter(pk=world["sam"].pk).update(change_passwd=False)
    settings.REQUIRE_AGENT_2FA = True
    c3 = anonymous()
    sign_in(c3)
    assert c3.get("/api/v1/auth/handoff").status_code == 403
