import base64
from types import SimpleNamespace

import pytest

from api.external import auth, payload
from api.management.commands import _cli, file, user
from api.problems import Problem


def key(**values):
    return SimpleNamespace(**({"ipaddr": "", "extra_ips": None, "dept_ids": None, "topic_ids": None} | values))


@pytest.mark.parametrize(("values", "ip", "allowed"), [
    ({}, "203.0.113.9", True),
    ({"ipaddr": "0.0.0.0"}, "203.0.113.9", True),  # noqa: S104
    ({"ipaddr": "10.0.0.5"}, "10.0.0.5", True),
    ({"ipaddr": "10.0.0.5"}, "10.0.0.6", False),
    ({"ipaddr": "10.0.0.5", "extra_ips": "192.168.1.0/24 2001:db8::/32"}, "192.168.1.77", True),
    ({"ipaddr": "10.0.0.5", "extra_ips": "192.168.1.0/24, 2001:db8::/32"}, "2001:db8::1", True),
    ({"ipaddr": "not an address"}, "10.0.0.5", False),
])
def test_a_key_only_works_from_its_addresses(values, ip, allowed):
    assert auth.allows_address(key(**values), ip) is allowed


def test_a_limited_key_is_held_to_its_departments_and_topics():
    limited = key(dept_ids="2,3", topic_ids="7")
    auth.check_limits(limited, 2, 7)
    for dept, topic in ((1, 7), (2, 8), (2, None)):
        with pytest.raises(Problem) as refused:
            auth.check_limits(limited, dept, topic)
        assert refused.value.status_code == 403
    auth.check_limits(key(), 99, None)


@pytest.mark.parametrize("sent", ["", "sha256:" + "a" * 64, "x" * 201])
def test_a_stored_hash_is_not_a_key(sent):
    assert auth.find(sent) is None


def test_messages_and_attachments_are_read_as_php_reads_them():
    assert payload.message("data:text/html,<b>Hi</b>") == ("<b>Hi</b>", "html")
    assert payload.message("data: not a uri") == ("data: not a uri", "text")
    assert payload.data_uri("data:text/plain;charset=utf-8;base64," + base64.b64encode(b"abc").decode()) == ("text/plain", b"abc")
    assert payload.data_uri("data:,a%20b") == ("text/plain", b"a b")
    with pytest.raises(Problem):
        payload.data_uri("data:text/plain;base64,***")
    for wrong in ("a string", [1], [{}], [{"name": "a", "data": ""}], [{}] * 21):
        with pytest.raises(Problem):
            payload.attachments(wrong)


def test_csv_rows_with_and_without_a_header():
    assert _cli.rows("email,NAME\na@b.gr,Άννα\n", ("Name", "Email")) == [{"Email": "a@b.gr", "Name": "Άννα"}]
    assert _cli.rows("Uni\n\nLib\n", ("Name",)) == [{"Name": "Uni"}, {"Name": "Lib"}]


def test_command_values():
    assert (file.size("2k"), file.size("1.5MB"), file.size("10")) == (2048, 1572864, 10)
    assert (user.flag("Yes"), user.flag("0")) == (True, False)
    with pytest.raises(ValueError, match="maybe"):
        user.flag("maybe")


def test_moving_a_file_keeps_the_old_copy_when_the_new_one_reads_back_wrong(monkeypatch):
    removed = []
    store = SimpleNamespace(write=lambda name, data, values: None)
    monkeypatch.setattr(file.plugins, "storage_for", lambda code: (store, {}))
    monkeypatch.setattr(file.files, "content", lambda f: b"original" if f.bk == "D" else b"broken")
    monkeypatch.setattr(file.files, "delete_content", removed.append)
    with pytest.raises(file.CommandError):
        file.move(file.File(pk=1, key="k", bk="D"), "F")
    assert removed == []
