import base64
from types import SimpleNamespace

import pytest

from api.admin_filters import Filters
from api.external import auth, catalog, payload, xmlformat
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


def test_an_xml_ticket_reads_like_the_json_one(monkeypatch):
    monkeypatch.setattr(payload.files, "max_size", lambda: 1000)
    monkeypatch.setattr(payload.files, "allowed", lambda name, mime: True)
    sent = xmlformat.parse(b"""<?xml version="1.0" encoding="UTF-8"?>
<ticket alert="false" autorespond="true" source="API">
  <name>Angry User</name><email>a@b.gr</email><subject>\xce\x94\xce\xbf\xce\xba\xce\xb9\xce\xbc\xce\xae</subject>
  <phone>318</phone><topicId>2</topicId>
  <message type="text/html"><![CDATA[<b>Hi</b>]]></message>
  <attachments>
    <file name="a.txt" type="text/plain"><![CDATA[ hello ]]></file>
    <file name="b.bin" type="image/gif" encoding="base64">
      YWJj
      ZGVm
    </file>
  </attachments>
</ticket>""")
    assert (sent["alert"], sent["autorespond"], sent["source"], sent["topicId"]) == (False, True, "API", "2")
    assert (sent["subject"], sent["phone"]) == ("Δοκιμή", "318")
    assert payload.message(sent["message"]) == ("<b>Hi</b>", "html")
    assert payload.message(xmlformat.parse(b"<t><message>data:,x</message></t>")["message"]) == ("data:,x", "text")
    assert payload.attachments(sent["attachments"]) == [("a.txt", "text/plain", b"hello"), ("b.bin", "image/gif", b"abcdef")]


def test_xml_lists_and_nested_settings():
    sent = xmlformat.parse(b"""<filter><name>n</name>
      <rules><rule><what>subject</what><how>contains</how><val>x</val></rule></rules>
      <actions><action type="email"><configuration><recipients>a@b.gr</recipients></configuration></action></actions>
    </filter>""")
    assert sent["rules"] == [{"what": "subject", "how": "contains", "val": "x"}]
    assert sent["actions"] == [{"type": "email", "configuration": {"recipients": "a@b.gr"}}]
    values = xmlformat.parse(b'<l update_existing="0"><values><value>a</value><value project_id="P1"/></values></l>')
    assert values == {"update_existing": False, "values": ["a", {"project_id": "P1"}]}


@pytest.mark.parametrize("sent", [
    b'<!DOCTYPE t [<!ENTITY a "aaaa">]><t><name>&a;</name></t>',
    b'<!DOCTYPE t SYSTEM "file:///etc/passwd"><t/>',
    b"<t>" * 20 + b"</t>" * 20,
    b"<t><name></t>",
    b"",
])
def test_dangerous_or_broken_xml_is_refused(sent):
    with pytest.raises(Problem) as refused:
        xmlformat.parse(sent)
    assert refused.value.status_code == 400


def test_xml_answers_escape_their_text():
    out = xmlformat.render({"total": 1, "tickets": [{"subject": "<a> & \x00b", "team": None, "open": True}], "1 bad": "x"})
    assert out.decode().split("\n", 1)[1] == (
        "<response><total>1</total><tickets><ticket><subject>&lt;a&gt; &amp; b</subject><team></team><open>true</open>"
        '</ticket></tickets><item name="1 bad">x</item></response>')


@pytest.mark.parametrize(("path", "headers", "answer"), [
    ("/api/tickets/topics.xml", {}, "application/problem+xml"),
    ("/api/tickets/topics", {"HTTP_ACCEPT": "application/xml"}, "application/problem+xml"),
    ("/api/tickets/topics.json", {"HTTP_ACCEPT": "application/xml"}, "application/problem+json"),
    ("/api/http.php/tickets.xml", {}, "application/problem+xml"),
])
def test_the_path_or_the_accept_header_picks_the_format(client, path, headers, answer):
    call = client.post if path.endswith("tickets.xml") else client.get
    response = call(path, secure=True, **headers)
    assert (response.status_code, response["Content-Type"]) == (401, answer)


def test_an_xml_filter_passes_the_admin_screens_validation():
    sent = xmlformat.parse(b"""<filter><name>n</name><isactive>false</isactive><execorder>5</execorder>
      <rules><rule><what>subject</what><how>contains</how><val>x</val></rule></rules>
      <actions><action type="reject"/></actions></filter>""")
    checked = Filters.Input(data=catalog._as_admin(sent, new=True))
    assert checked.is_valid(), checked.errors
    assert (checked.validated_data["is_active"], checked.validated_data["order"]) == (False, 5)
    assert checked.validated_data["rules"][0]["field"] == "subject"
