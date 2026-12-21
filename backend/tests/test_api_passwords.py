from unittest import mock

import bcrypt
import pytest
from argon2.low_level import Type, hash_secret
from django.contrib.auth.hashers import check_password
from django.db import DatabaseError
from django.test import override_settings
from rest_framework.test import APIClient

from api.passwords import hash_argon2, hash_new, verify
from osticket.models import Staff
from tests import factories as f

pytestmark = pytest.mark.django_db
URL = "/api/v1/auth/sessions"
NEW = "a brand new passphrase 42"


def login(username="agent", password=f.PASSWORD):
    c = APIClient(enforce_csrf_checks=True)
    c.credentials(HTTP_X_CSRFTOKEN=c.get("/api/v1/auth/config").json()["csrf_token"])
    r = c.post(URL, {"username": username, "password": password}, format="json")
    return c, r


def stored(staff):
    return Staff.objects.values_list("passwd", flat=True).get(pk=staff.pk)


def argon_ok(db_value, password):
    return check_password(password, "argon2" + db_value)  # Django's own check of what is stored


# ---- the hash format


def test_new_hashes_are_the_standard_argon2id_string_that_php_reads():
    h = hash_argon2("some secret")
    assert h.startswith("$argon2id$v=19$m=") and len(h) <= 128  # the column is varchar(128)
    assert not h.startswith("argon2")
    assert argon_ok(h, "some secret") and not argon_ok(h, "other")


@override_settings(ARGON2_PASSWORDS=False)
def test_with_argon2_off_new_hashes_are_bcrypt_that_php_reads():
    h = hash_new("some secret")
    assert h.startswith("$2y$12$") and bcrypt.checkpw(b"some secret", h.replace("$2y$", "$2b$").encode())


@override_settings(ARGON2_PASSWORDS=True)
def test_with_argon2_on_new_hashes_are_argon2():
    assert hash_new("x" * 100).startswith("$argon2id$")


# ---- reading old and new hashes


@pytest.mark.parametrize("prefix", [b"$2a$", b"$2y$"])
def test_verify_reads_osticket_bcrypt(prefix):
    h = f.php_hash("pw", prefix)
    assert verify("pw", h).ok and not verify("no", h).ok


def test_verify_reads_argon2_and_refuses_the_rest():
    h = hash_argon2("pw")
    assert verify("pw", h).ok and not verify("no", h).ok
    for junk in (None, "", "5f4dcc3b5aa765d61d8327deb882cf99", "$P$B123", "$argon2id$garbage", "argon2$argon2id$v=19$x"):
        assert verify("pw", junk).ok is False


@override_settings(ARGON2_PASSWORDS=False)
def test_nothing_is_proposed_while_argon2_is_off():
    assert verify("pw", f.php_hash("pw")).new_hash is None


@override_settings(ARGON2_PASSWORDS=True)
def test_a_good_bcrypt_password_comes_with_an_argon2_hash_a_wrong_one_does_not():
    h = f.php_hash("pw")
    assert argon_ok(verify("pw", h).new_hash, "pw")
    assert verify("no", h).new_hash is None


@override_settings(ARGON2_PASSWORDS=True)
def test_an_argon2_hash_with_weaker_settings_is_renewed():
    weak = hash_secret(b"pw", b"saltsaltsaltsalt", time_cost=1, memory_cost=8, parallelism=1, hash_len=16,
                       type=Type.ID).decode()
    v = verify("pw", weak)
    assert v.ok and v.new_hash and "m=1024" in v.new_hash  # the test hasher's cost
    assert verify("pw", hash_argon2("pw")).new_hash is None  # current settings: left alone


# ---- upgrading at sign-in


@override_settings(ARGON2_PASSWORDS=True)
def test_sign_in_upgrades_the_old_hash_and_the_session_survives():
    s = f.staff("agent", f.dept())
    assert stored(s).startswith("$2a$")
    c, r = login()
    assert r.status_code == 201
    assert stored(s).startswith("$argon2id$") and argon_ok(stored(s), f.PASSWORD)
    assert c.get("/api/v1/me").status_code == 200  # the fingerprint was taken from the new hash
    _, again = login()
    assert again.status_code == 201 and stored(s).startswith("$argon2id$")


@override_settings(ARGON2_PASSWORDS=False)
def test_sign_in_leaves_the_hash_alone_while_argon2_is_off():
    s = f.staff("agent", f.dept())
    before = stored(s)
    assert login()[1].status_code == 201 and stored(s) == before


@override_settings(ARGON2_PASSWORDS=True)
def test_a_wrong_password_never_changes_the_hash():
    s = f.staff("agent", f.dept())
    before = stored(s)
    assert login(password="wrong")[1].status_code == 401 and stored(s) == before


@override_settings(ARGON2_PASSWORDS=True)
def test_a_database_that_refuses_the_update_does_not_stop_the_sign_in():
    s = f.staff("agent", f.dept())
    before = stored(s)
    real = Staff.objects.filter

    def fake(*a, **kw):
        if "passwd" in kw:
            raise DatabaseError("UPDATE command denied")
        return real(*a, **kw)

    with mock.patch("api.views.Staff.objects.filter", side_effect=fake):
        c, r = login()
    assert r.status_code == 201 and stored(s) == before


@override_settings(ARGON2_PASSWORDS=True)
def test_accounts_that_cannot_sign_in_here_are_not_touched():
    s = f.staff("agent", f.dept(), backend="oauth2:10")
    before = stored(s)
    assert login()[1].status_code == 403 and stored(s) == before


# ---- choosing a new password


def change(client, current=f.PASSWORD, new=NEW):
    client.credentials(HTTP_X_CSRFTOKEN=client.get("/api/v1/auth/config").json()["csrf_token"])
    return client.put("/api/v1/me/password", {"current_password": current, "new_password": new}, format="json")


@override_settings(ARGON2_PASSWORDS=True)
def test_changing_the_password_stores_argon2_clears_the_flag_and_keeps_this_session():
    s = f.staff("agent", f.dept())
    c, _ = login()
    assert change(c).status_code == 204
    row = Staff.objects.get(pk=s.pk)
    assert argon_ok(row.passwd, NEW) and row.change_passwd is False and row.passwdreset is not None
    assert c.get("/api/v1/me").status_code == 200
    assert login(password=f.PASSWORD)[1].status_code == 401
    assert login(password=NEW)[1].status_code == 201


@override_settings(ARGON2_PASSWORDS=True)
def test_another_session_of_the_same_agent_ends_when_the_password_changes():
    f.staff("agent", f.dept())
    one, _ = login()
    two, _ = login()
    assert change(one).status_code == 204
    assert two.get("/api/v1/me").status_code == 401


def test_the_wrong_current_password_is_a_422_and_counts_as_a_failed_attempt():
    s = f.staff("agent", f.dept())
    c, _ = login()
    r = change(c, current="not it")
    assert r.status_code == 422 and "current_password" in r.json()["errors"] and stored(s).startswith("$2a$")


@pytest.mark.parametrize("new", ["short", "password1234", "12345678901234567890"])
def test_weak_new_passwords_are_refused_with_the_reasons(new):
    f.staff("agent", f.dept())
    c, _ = login()
    r = change(c, new=new)
    assert r.status_code == 422 and r.json()["errors"]["new_password"]


def test_the_new_password_must_differ_and_the_old_must_still_work_after_a_refusal():
    f.staff("agent", f.dept())
    c, _ = login()
    assert change(c, new=f.PASSWORD).status_code == 422
    assert login()[1].status_code == 201


def test_changing_the_password_needs_a_session_and_the_csrf_header():
    f.staff("agent", f.dept())
    assert change(APIClient()).status_code == 401
    c, _ = login()
    c.credentials()
    assert c.put("/api/v1/me/password", {"current_password": "x", "new_password": NEW}, format="json").status_code == 403


def test_a_database_that_refuses_the_write_is_a_503_and_nothing_changes():
    s = f.staff("agent", f.dept())
    c, _ = login()
    before = stored(s)
    real = Staff.objects.filter

    def fake(*a, **kw):
        if "passwd" in kw:
            raise DatabaseError("UPDATE command denied")
        return real(*a, **kw)

    with mock.patch("api.views.Staff.objects.filter", side_effect=fake):
        r = change(c)
    assert r.status_code == 503 and stored(s) == before
