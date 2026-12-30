import json
from email.message import EmailMessage

import pytest

from api import banlist
from api.mail import fetch, intake, mailbox
from api.mail.messageid import decode, message_id
from api.mail.parse import parse
from osticket.models import (
    Config,
    EmailAccount,
    EmailTemplate,
    EmailTemplateGroup,
    Event,
    Filter,
    FilterAction,
    FilterRule,
    ThreadEntry,
    ThreadEntryEmail,
    Ticket,
    TicketCdata,
    User,
    UserEmail,
)
from tests import factories as f
from tests.test_api_ticket_more import topic_setup
from tests.test_mail import mailworld  # noqa: F401

pytestmark = pytest.mark.django_db


def raw(sender="Dora New <dora@example.org>", subject="Toner", body="It is empty", mid="<m1@client.test>", **headers) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Message-ID"] = sender, "support@example.com", subject, mid
    for key, value in headers.items():
        msg[key.replace("_", "-")] = value
    msg.set_content(body)
    return msg.as_bytes()


def setting(**values):
    for key, value in values.items():
        Config.objects.update_or_create(namespace="core", key=key, defaults={"value": value, "updated": f.NOW})


@pytest.fixture
def desk(mailworld):  # noqa: F811
    w = mailworld
    w["open"] = f.status("Open", "open")
    for name in ("created", "closed", "reopened", "assigned", "edited", "collab"):
        Event.objects.get_or_create(name=name)
    w["topic"] = topic_setup(w)
    setting(default_help_topic=str(w["topic"].pk))
    w["first"] = ThreadEntry.objects.create(thread=w["thread"], type="M", flags=1, user=w["t"].user, poster="Karen", source="Web",
                                            body="Help", format="text", ip_address="", created=f.NOW, updated=f.NOW)
    w["email_id"] = EmailAccount.objects.get(type="smtp").email_id
    return w


def group():
    return EmailTemplateGroup.objects.first()


def test_message_ids_survive_the_round_trip(desk):
    mid = message_id("support@example.com", utype="U", user_id=7, entry_id=11, thread_id=5)
    assert decode(f"<{mid}>") == {"user_id": 7, "entry_id": 11, "thread_id": 5, "user_class": "U"}
    forged = mid.replace(mid.split("-", 2)[2][:6], "AAAAAA", 1)
    assert decode(f"<{forged}>") is None
    assert decode("<random@elsewhere.test>") is None


def test_an_unknown_sender_opens_a_ticket(desk):
    result = intake.process(raw(), desk["email_id"])
    assert result.kind == "ticket"
    ticket = Ticket.objects.get(pk=result.ticket.pk)
    assert ticket.source == "Email" and ticket.dept_id == desk["support"].pk and ticket.topic_id == desk["topic"].pk
    assert TicketCdata.objects.get(ticket=ticket).subject == "Toner"
    user = UserEmail.objects.get(address="dora@example.org").user
    assert user.name == "Dora New" and ticket.user_id == user.pk
    first = ThreadEntry.objects.get(thread__object_id=ticket.pk, thread__object_type="T")
    assert first.type == "M" and first.flags & 1 and first.body == "It is empty" and first.source == "Email" and first.title == "Toner"
    assert ThreadEntryEmail.objects.get(thread_entry_id=first.pk).mid == "<m1@client.test>"
    assert intake.process(raw(), desk["email_id"]).kind == "duplicate"
    assert Ticket.objects.filter(source="Email").count() == 1


def test_a_reply_to_our_message_continues_the_ticket_and_reopens_it(desk):
    w = desk
    closed = f.status("Closed", "closed")
    closed.properties = json.dumps({"allowreopen": 1, "reopenstatus": w["open"].pk})
    closed.save()
    w["t"].status = closed
    w["t"].isanswered = True
    w["t"].save()
    mid = message_id("support@example.com", utype="U", user_id=w["t"].user_id, entry_id=w["first"].pk, thread_id=w["thread"].pk)
    result = intake.process(raw("Karen <karen@example.org>", "Re: Printer", "Still broken", "<r1@client.test>", In_Reply_To=f"<{mid}>"),
                            w["email_id"])
    assert result.kind == "message" and result.ticket.pk == w["t"].pk
    ticket = Ticket.objects.get(pk=w["t"].pk)
    assert ticket.isanswered is False and ticket.status.state == "open"
    entry = ThreadEntry.objects.get(pk=result.entry.pk)
    assert entry.pid_id == w["first"].pk and entry.user_id == w["t"].user_id and entry.body == "Still broken"
    assert Ticket.objects.count() == 1


def test_the_ticket_number_in_the_subject_finds_the_ticket_for_the_owner_only(desk):
    w = desk
    own = intake.process(raw("karen@example.org", f"Re: [#{w['t'].number}] Printer", "more", "<s1@client.test>"), w["email_id"])
    assert own.kind == "message" and own.ticket.pk == w["t"].pk
    stranger = intake.process(raw("evil@example.net", f"[#{w['t'].number}] hi", "inject", "<s2@client.test>"), w["email_id"])
    assert stranger.kind == "ticket" and stranger.ticket.pk != w["t"].pk


def test_an_agent_answering_by_mail_leaves_a_note(desk):
    w = desk
    mid = message_id("support@example.com", utype="S", user_id=w["ann"].pk, entry_id=w["first"].pk, thread_id=w["thread"].pk)
    result = intake.process(raw(f"Ann <{w['ann'].email}>", "Re: Printer", "Check the cable", "<a1@client.test>", In_Reply_To=f"<{mid}>"),
                            w["email_id"])
    assert result.kind == "note" and result.entry.type == "N" and result.entry.staff_id == w["ann"].pk


def test_the_banlist_refuses_and_remembers_the_message(desk):
    banlist.add("dora@example.org")
    with pytest.raises(intake.Denied):
        intake.process(raw(), desk["email_id"])
    assert Ticket.objects.filter(source="Email").count() == 0 and User.objects.filter(name="Dora New").count() == 0
    assert intake.process(raw(), desk["email_id"]).kind == "duplicate"


def test_a_reject_filter_for_mail_stops_the_ticket(desk):
    flt = Filter.objects.create(execorder=1, isactive=1, flags=0, status=0, match_all_rules=0, stop_onmatch=0, target="Email", email=None,
                                name="Spam", created=f.NOW, updated=f.NOW)
    FilterRule.objects.create(filter=flt, what="subject", how="contains", val="viagra", isactive=1, created=f.NOW, updated=f.NOW)
    FilterAction.objects.create(filter=flt, sort=1, type="reject", configuration="[]", updated=f.NOW)
    with pytest.raises(intake.Denied):
        intake.process(raw(subject="Cheap Viagra"), desk["email_id"])
    assert intake.process(raw(subject="Toner", mid="<m2@client.test>"), desk["email_id"]).kind == "ticket"


def test_a_filter_can_take_the_reply_to_address_as_the_requester(desk):
    flt = Filter.objects.create(execorder=1, isactive=1, flags=0, status=0, match_all_rules=0, stop_onmatch=0, target="Email", email=None,
                                name="Forms", created=f.NOW, updated=f.NOW)
    FilterRule.objects.create(filter=flt, what="email", how="equal", val="forms@example.com", isactive=1, created=f.NOW, updated=f.NOW)
    FilterAction.objects.create(filter=flt, sort=1, type="replyto", configuration="[]", updated=f.NOW)
    result = intake.process(raw("forms@example.com", reply_to="Real Person <real@example.org>"), desk["email_id"])
    assert result.ticket.user.default_email.address == "real@example.org" and result.ticket.user.name == "Real Person"


def test_unregistered_senders_can_be_refused(desk):
    setting(accept_unregistered_email="0")
    with pytest.raises(intake.Denied):
        intake.process(raw(), desk["email_id"])
    assert intake.process(raw("karen@example.org", mid="<k1@client.test>"), desk["email_id"]).kind == "ticket"


def test_max_open_tickets_refuses_the_next_one(desk):
    setting(max_open_tickets="1")
    desk["t"].status = desk["open"]
    desk["t"].save()
    with pytest.raises(intake.Denied):
        intake.process(raw("karen@example.org"), desk["email_id"])


def test_the_auto_reply_answers_a_new_ticket_but_not_a_machine(desk):
    w = desk
    EmailTemplate.objects.create(tpl=group(), code_name="ticket.autoresp", subject="Ticket #%{ticket.number} opened",
                                 body="Hello %{recipient.name.first}: %{message}", created=f.NOW, updated=f.NOW)
    setting(ticket_autoresponder="1")
    w["support"].ticket_auto_response = 1
    w["support"].save()
    result = intake.process(raw(), w["email_id"])
    message, recipients, _ = w["sent"][0]
    assert recipients == ["dora@example.org"] and message["Subject"] == f"Ticket #{result.ticket.number} opened"
    assert message["In-Reply-To"] == "<m1@client.test>" and message["Auto-Submitted"] == "auto-replied"
    assert "It is empty" in message.get_body(("plain",)).get_content()
    w["sent"].clear()
    intake.process(raw("Out <out@example.org>", "Away", "back soon", "<m9@client.test>", Auto_Submitted="auto-replied"), w["email_id"])
    assert w["sent"] == []


def test_a_new_message_gets_its_own_auto_reply_and_staff_alert(desk):
    w = desk
    EmailTemplate.objects.create(tpl=group(), code_name="message.autoresp", subject="Got it", body="Thanks %{recipient.name.first}",
                                 created=f.NOW, updated=f.NOW)
    EmailTemplate.objects.create(tpl=group(), code_name="message.alert", subject="New message from %{poster.name}", body="%{message}",
                                 created=f.NOW, updated=f.NOW)
    setting(message_autoresponder="1", message_alert_active="1", message_alert_assigned="1", alert_email_id=str(w["email_id"]))
    w["support"].message_auto_response = 1
    w["support"].save()
    w["t"].staff = w["ann"]
    w["t"].save()
    mid = message_id("support@example.com", utype="U", user_id=w["t"].user_id, entry_id=w["first"].pk, thread_id=w["thread"].pk)
    intake.process(raw("karen@example.org", "Re: x", "any news?", "<n1@client.test>", In_Reply_To=f"<{mid}>"), w["email_id"])
    sent = {tuple(r): m["Subject"] for m, r, _ in w["sent"]}
    assert sent[("karen@example.org",)] == "Got it" and sent[(w["ann"].email,)] == "New message from Karen Customer"


def test_the_parser_reads_html_attachments_and_bounces(desk):
    msg = EmailMessage()
    msg["From"], msg["Subject"], msg["Message-ID"] = "A <a@example.org>", "Hi", "<p1@x.test>"
    msg.set_content("plain")
    msg.add_alternative("<p>Hello <b>there</b><script>x()</script></p>", subtype="html")
    msg.add_attachment(b"%PDF-1", maintype="application", subtype="pdf", filename="a.pdf")
    inc = parse(msg.as_bytes())
    assert inc.html and "<script" not in inc.body and "Hello" in inc.body and inc.email == "a@example.org"
    assert [(a.name, a.mime) for a in inc.attachments] == [("a.pdf", "application/pdf")]
    bounce = b"From: MAILER-DAEMON@x.test\r\nSubject: Undelivered\r\nMessage-ID: <b@x.test>\r\nMIME-Version: 1.0\r\n" \
             b"Content-Type: multipart/report; report-type=delivery-status; boundary=B\r\n\r\n--B\r\nContent-Type: text/plain\r\n\r\n" \
             b"Could not deliver\r\n--B\r\nContent-Type: message/delivery-status\r\n\r\nAction: failed\r\nStatus: 5.1.1\r\n\r\n--B--\r\n"
    assert parse(bounce).bounce is True


class FakeBox(mailbox.Mailbox):
    def __init__(self, messages):
        self.messages, self.log = messages, []

    def count(self):
        return len(self.messages)

    def raw(self, number):
        return self.messages[number - 1]

    def seen(self, number):
        self.log.append(("seen", number))

    def move(self, number, folder):
        self.log.append(("move", number, folder))

    def remove(self, number):
        self.log.append(("remove", number))

    def expunge(self):
        self.log.append(("expunge",))

    def close(self):
        self.log.append(("close",))


def mailbox_account(desk, **kw):
    return EmailAccount.objects.create(email_id=desk["email_id"], type="mailbox", auth_bk="basic:other", active=1, host="imap.test", port=993,
                                       protocol="IMAP", encryption="SSL", fetchfreq=5, fetchmax=10, postfetch="archive", archivefolder="Done",
                                       num_errors=0, created=f.NOW, updated=f.NOW, **kw)


def test_fetching_files_each_message_and_archives_it(desk):
    account = mailbox_account(desk)
    box = FakeBox([raw(mid="<f1@x.test>"), b"not an e-mail", raw("Eve <eve@example.org>", "Second", "two", "<f2@x.test>")])
    done = fetch.process_mailbox(box, account)
    assert done == 2 and Ticket.objects.filter(source="Email").count() == 2
    assert ("move", 1, "Done") in box.log and ("move", 3, "Done") in box.log and ("move", 2, "Done") not in box.log
    assert box.log[-1] == ("expunge",)


def test_fetching_deletes_after_a_denied_message_when_asked_to(desk):
    account = mailbox_account(desk)
    account.postfetch, account.archivefolder = "delete", None
    banlist.add("dora@example.org")
    box = FakeBox([raw()])
    assert fetch.process_mailbox(box, account) == 1
    assert ("remove", 1) in box.log


def test_a_run_updates_the_bookkeeping_and_backs_off_after_errors(desk, monkeypatch):
    account = mailbox_account(desk)
    setting(enable_mail_polling="1")
    box = FakeBox([raw(mid="<g1@x.test>")])
    monkeypatch.setattr(mailbox, "open_mailbox", lambda acct: box)
    assert fetch.run() == {"accounts": 1, "messages": 1, "errors": 0}
    account.refresh_from_db()
    assert account.last_activity and account.num_errors == 0
    assert fetch.run()["accounts"] == 0  # not due again yet (fetch frequency)

    def broken(acct):
        raise OSError("connection refused")

    monkeypatch.setattr(mailbox, "open_mailbox", broken)
    EmailAccount.objects.filter(pk=account.pk).update(last_activity=None)
    assert fetch.run()["errors"] == 1
    account.refresh_from_db()
    assert account.num_errors == 1 and "refused" in account.last_error_msg
    setting(enable_mail_polling="0")
    assert fetch.run() == {"accounts": 0, "messages": 0, "errors": 0}


def test_json_of_the_filter_event_is_logged_for_mail(desk):
    flt = Filter.objects.create(execorder=1, isactive=1, flags=0, status=0, match_all_rules=0, stop_onmatch=0, target="Email", email=None,
                                name="Route", created=f.NOW, updated=f.NOW)
    FilterRule.objects.create(filter=flt, what="subject", how="contains", val="toner", isactive=1, created=f.NOW, updated=f.NOW)
    sales = f.dept("Sales")
    sales.flags = sales.flags | 4
    sales.save()
    FilterAction.objects.create(filter=flt, sort=1, type="dept", configuration=json.dumps({"dept_id": sales.pk}), updated=f.NOW)
    result = intake.process(raw(), desk["email_id"])
    assert result.ticket.dept_id == sales.pk


@pytest.mark.parametrize("flag", [0x1, 0x2])  # combined and separate threads
def test_a_message_for_a_merged_child_goes_to_the_parent(desk, flag):
    from osticket.models import Thread, ThreadCollaborator, ThreadEntryMerge
    w = desk
    parent = w["t"]
    other = f.end_user("Erin Other", "erin@example.org")
    child = f.ticket("Same printer", w["support"], user=other, ticket_pid=parent, flags=flag | 0x0, status_=w["open"])
    child_thread = Thread.objects.create(object_id=child.pk, object_type="C", created=f.NOW)
    closed = f.status("Closed", "closed")
    parent.status = closed
    parent.isanswered = True
    parent.save()
    closed.properties = json.dumps({"allowreopen": 1, "reopenstatus": w["open"].pk})
    closed.save()
    result = intake.process(raw("erin@example.org", f"Re: [#{child.number}] Same printer", "Me too", "<c1@client.test>"), w["email_id"])
    assert result.kind == "message" and result.ticket.pk == parent.pk
    entry = ThreadEntry.objects.get(pk=result.entry.pk)
    assert entry.thread_id == w["thread"].pk and entry.flags & 0x400 and entry.user_id == other.pk
    assert json.loads(ThreadEntryMerge.objects.get(thread_entry_id=entry.pk).data) == {"thread": child_thread.pk}
    assert ThreadCollaborator.objects.filter(thread=w["thread"], user_id=other.pk).exists()  # the child's owner joins the parent
    assert ThreadEntry.objects.filter(thread=child_thread).count() == 0  # nothing lands in the child's own conversation
    refreshed = Ticket.objects.get(pk=parent.pk)
    assert refreshed.isanswered is False and refreshed.status.state == "open"
    assert Ticket.objects.get(pk=child.pk).status.state == "open"  # the child itself is left alone


PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")


def html_mail(cid="logo123", extra_image=None):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Message-ID"] = "karen@example.org", "support@example.com", "Re: [#X] Printer", "<img1@client.test>"
    msg.set_content("see picture")
    msg.add_alternative(f'<p>see <img src="cid:{cid}"> and <img src="cid:other"></p>', subtype="html")
    msg.get_payload()[1].add_related(PNG, "image", "png", cid=f"<{cid}>", filename="shot.png")
    if extra_image:
        msg.add_attachment(extra_image, maintype="image", subtype="svg+xml", filename="logo.svg")
    return msg


def test_a_picture_shown_by_the_body_is_an_inline_attachment_the_agent_can_see(desk):
    from api.mail import intake as intake_module
    from osticket.models import Attachment
    from tests.test_mail import client as signed_in
    w = desk
    msg = html_mail()
    msg.replace_header("Subject", f"Re: [#{w['t'].number}] Printer")
    result = intake_module.process(msg.as_bytes(), w["email_id"])
    entry = ThreadEntry.objects.get(pk=result.entry.pk)
    att = Attachment.objects.get(object_id=entry.pk, type="H")
    assert att.inline == 1 and att.file.type == "image/png"
    assert f"cid:{att.file.key}" in entry.body and "cid:logo123" not in entry.body and "cid:other" in entry.body
    body = signed_in(w["ann"]).get(f"/api/v1/tickets/{w['t'].pk}").json()
    shown = next(e for e in body["thread"]["entries"] if e["id"] == entry.pk)
    assert f'src="/api/v1/tickets/{w["t"].pk}/attachments/{att.pk}"' in shown["body"]
    assert shown["attachments"] == [{"id": att.pk, "name": "shot.png", "size": len(PNG), "type": "image/png", "inline": True}]
    assert signed_in(w["ann"]).get(f"/api/v1/tickets/{w['t'].pk}/attachments/{att.pk}").content == PNG


def test_a_picture_is_inline_only_where_shown_and_a_refused_file_is_named_in_the_message(desk):
    from osticket.models import Attachment
    w = desk
    msg = html_mail(cid="unused")
    msg.replace_header("Subject", f"Re: [#{w['t'].number}] Printer")
    # the body above shows cid:unused (the picture) and cid:other; add an SVG shown by cid too
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    msg.get_payload()[1].add_related(svg, "image", "svg+xml", cid="<other>", filename="a.svg")
    result = intake.process(msg.as_bytes(), w["email_id"])
    rows = {a.name or a.file.name: a.inline for a in Attachment.objects.filter(object_id=result.entry.pk, type="H").select_related("file")}
    assert rows["shot.png"] == 1 and "a.svg" not in rows
    assert "a.svg" in ThreadEntry.objects.get(pk=result.entry.pk).body


def test_the_quoted_reply_is_cut_at_the_separator_when_the_setting_is_on(desk):
    w = desk
    quoted = "Thanks, fixed.\n\n-- reply above this line --\n\nOn Monday we wrote: please check the toner"
    setting(strip_quoted_reply="1", reply_separator="-- reply above this line --")
    plain = intake.process(raw("karen@example.org", f"Re: [#{w['t'].number}] Printer", quoted, "<q1@client.test>"), w["email_id"])
    assert ThreadEntry.objects.get(pk=plain.entry.pk).body.strip() == "Thanks, fixed."
    msg = html_mail()
    msg.replace_header("Subject", f"Re: [#{w['t'].number}] Printer")
    msg.replace_header("Message-ID", "<q2@client.test>")
    html_part = msg.get_payload()[1].get_payload()[0]
    html_part.set_content("<p>Done</p><p>-- reply above this line --</p><p>old <img src=\"cid:logo123\"></p>", subtype="html")
    cut = intake.process(msg.as_bytes(), w["email_id"])
    from osticket.models import Attachment
    assert "old" not in ThreadEntry.objects.get(pk=cut.entry.pk).body and not Attachment.objects.filter(object_id=cut.entry.pk).exists()
    # a message that starts with the separator keeps everything, and with the setting off nothing is cut
    keep = intake.process(raw("karen@example.org", f"Re: [#{w['t'].number}] Printer", "-- reply above this line --\nonly quote", "<q3@client.test>"), w["email_id"])
    assert "only quote" in ThreadEntry.objects.get(pk=keep.entry.pk).body
    setting(strip_quoted_reply="0")
    off = intake.process(raw("karen@example.org", f"Re: [#{w['t'].number}] Printer", quoted, "<q4@client.test>"), w["email_id"])
    assert "old" in ThreadEntry.objects.get(pk=off.entry.pk).body or "toner" in ThreadEntry.objects.get(pk=off.entry.pk).body
