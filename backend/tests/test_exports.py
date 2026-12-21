import csv
import io
import zipfile

import pytest

from api import exports
from api.files import store
from osticket.models import Attachment, Event, Task, TaskCdata, Thread, ThreadEntry, ThreadEvent
from tests import factories as f
from tests import test_api_ticket_actions as base

pytestmark = pytest.mark.django_db
login, url, world = base.login, base.url, base.world


def text(response) -> str:
    return b"".join(response.streaming_content if response.streaming else [response.content]).decode("utf-8")


def rows(response):
    body = text(response)
    assert body.startswith("\ufeff")
    return list(csv.reader(io.StringIO(body[1:])))


def test_the_csv_export_has_the_standard_columns_and_the_list_filters(world):
    other = f.ticket("Closed one", world["dept"], status_=world["closed"])
    c = login(world["ann"])
    r = c.get("/api/v1/tickets/export")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv") and "attachment" in r["Content-Disposition"]
    table = rows(r)
    assert table[0][:4] == ["Ticket Number", "First Message", "Date Created", "Subject"] and len(table[0]) == 25
    assert [row[3] for row in table[1:]] == ["Mine"] and table[1][1] == "Help" and table[1][10] == "Open"
    assert {row[0] for row in rows(c.get("/api/v1/tickets/export?status=any"))[1:]} == {world["t"].number, other.number}
    assert len(rows(c.get("/api/v1/tickets/export?status=any"))) == 3
    assert c.get("/api/v1/tickets/export?status=nope").status_code == 422


def test_the_csv_counts_and_spreadsheet_safety(world):
    t = world["t"]
    ThreadEntry.objects.create(thread=world["thread"], type="R", flags=0, poster="Ann", source="", body="=cmd()", format="text",
                               ip_address="", created=f.NOW, updated=f.NOW)
    e = ThreadEntry.objects.filter(type="R").get()
    Attachment.objects.create(object_id=e.pk, type="H", file=store("a.txt", b"x"), name=None, inline=0, lang=None)
    Event.objects.get_or_create(name="reopened")
    ThreadEvent.objects.create(thread=world["thread"], thread_type="T", event=Event.objects.get(name="reopened"), username="ann", uid_type="S",
                               annulled=0, timestamp=f.NOW)
    Task.objects.create(object_id=t.pk, object_type="T", number="T1", flags=1, created=f.NOW, updated=f.NOW)
    type(t).objects.filter(pk=t.pk).update(number="=1+1")
    row = rows(login(world["ann"]).get("/api/v1/tickets/export"))[1]
    assert row[0] == "'=1+1"
    assert row[21:25] == ["2", "1", "1", "1"]  # thread, reopen, attachments, tasks


def test_only_visible_tickets_are_exported(world):
    from osticket.models import Role
    other_dept = f.dept("Secret")
    f.ticket("Hidden", other_dept, status_=world["open"])
    stranger = f.staff("stranger", world["dept"], role=Role.objects.get(pk=world["ann"].role_id), assigned_only=True)
    assert len(rows(login(stranger).get("/api/v1/tickets/export?status=any"))) == 1  # only the header
    assert "Hidden" not in text(login(world["ann"]).get("/api/v1/tickets/export?status=any"))


def test_the_delimiter_follows_the_language(world):
    c = login(world["ann"])
    assert text(c.get("/api/v1/tickets/export", HTTP_ACCEPT_LANGUAGE="el-GR,el;q=0.9")).split("\n")[0].count(";") == 24
    assert text(c.get("/api/v1/tickets/export", HTTP_ACCEPT_LANGUAGE="en-US")).split("\n")[0].count(",") == 24
    assert text(c.get("/api/v1/tickets/export?delimiter=;", HTTP_ACCEPT_LANGUAGE="en-US")).split("\n")[0].count(";") == 24


def test_print_gives_a_pdf(world):
    c = login(world["ann"])
    r = c.get(url(world["t"], "/print"))
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert f"Ticket-{world['t'].number}.pdf" in r["Content-Disposition"]
    assert c.get(url(world["t"], "/print?psize=A4&notes=1&events=1")).status_code == 200
    assert c.get(url(world["t"], "/print?psize=Tabloid")).status_code == 422
    assert c.get("/api/v1/tickets/99999/print").status_code == 404


def test_print_needs_the_right_to_see_the_ticket(world):
    from osticket.models import Role
    outsider = f.staff("outsider", f.dept("Other"), role=Role.objects.get(pk=world["ann"].role_id), assigned_only=True)
    assert login(outsider).get(url(world["t"], "/print")).status_code == 404
    assert login(outsider).get(url(world["t"], "/archive")).status_code == 404


def test_the_pdf_text_has_the_ticket_and_notes_only_when_asked(world, monkeypatch):
    ThreadEntry.objects.create(thread=world["thread"], type="N", flags=0, poster="Ann", source="", body="<p>secret note</p>", format="html",
                               ip_address="", created=f.NOW, updated=f.NOW)
    seen = []
    original = exports.TicketPDF.paragraph
    monkeypatch.setattr(exports.TicketPDF, "paragraph", lambda self, text, size=10: (seen.append(text), original(self, text, size))[1])
    c = login(world["ann"])
    c.get(url(world["t"], "/print"))
    assert "Help" in seen and "secret note" not in seen
    seen.clear()
    c.get(url(world["t"], "/print?notes=1"))
    assert "secret note" in seen


def test_zip_has_the_pdf_attachments_and_tasks(world):
    t = world["t"]
    entry = ThreadEntry.objects.get(thread=world["thread"])
    for name in ("report.txt", "report.txt", "../evil.sh"):
        Attachment.objects.create(object_id=entry.pk, type="H", file=store(name.rsplit("/")[-1], name.encode()), name=name, inline=0, lang=None)
    Attachment.objects.create(object_id=entry.pk, type="H", file=store("logo.png", b"png"), name="logo.png", inline=1, lang=None)
    task = Task.objects.create(object_id=t.pk, object_type="T", number="TSK1", flags=1, dept=world["dept"], created=f.NOW, updated=f.NOW)
    TaskCdata.objects.create(task=task, title="Fix it")
    task_thread = Thread.objects.create(object_id=task.pk, object_type="A", created=f.NOW)
    ThreadEntry.objects.create(thread=task_thread, type="N", flags=0, poster="Ann", source="", body="on it", format="text", ip_address="",
                               created=f.NOW, updated=f.NOW)
    c = login(world["ann"])
    r = c.get(url(t, "/archive"))
    assert r.status_code == 200 and r["Content-Type"] == "application/zip" and f"ticket-{t.number}.zip" in r["Content-Disposition"]
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert f"{t.number}.pdf" in names and f"{t.number}/report.txt" in names and f"{t.number}/report (2).txt" in names
    assert f"{t.number}/evil.sh" in names and not any("logo" in n or ".." in n for n in names) and not any("tasks" in n for n in names)
    full = zipfile.ZipFile(io.BytesIO(c.get(url(t, "/archive?tasks=1&notes=1")).content))
    assert f"{t.number}/tasks/TSK1.pdf" in full.namelist()
    assert full.read(f"{t.number}/report.txt") == b"report.txt"
    assert full.read(f"{t.number}.pdf").startswith(b"%PDF")


def test_helpers():
    assert exports.safe_name("../../etc/passwd") == "passwd" and exports.safe_name("a\x00b\\c.txt") == "c.txt"
    assert exports.safe_name("..") == "attachment" and exports.safe_name(None) == "attachment"
    assert exports.safe_cell("  =HYPERLINK()") .startswith("'") and exports.safe_cell("plain") == "plain" and exports.safe_cell(None) == ""
    used = set()
    assert [exports.unique(used, "d/a.txt") for _ in range(3)] == ["d/a.txt", "d/a (2).txt", "d/a (3).txt"]
