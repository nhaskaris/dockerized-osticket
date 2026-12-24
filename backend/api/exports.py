"""Ticket extras: the CSV export of a list, a ticket printed as a PDF, and a ticket as a ZIP archive
(PHP: export, print, zip). Same permissions as reading the ticket: only tickets the agent may see."""

import base64
import csv
import io
import json
import re
import zipfile
import zlib
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, Min
from django.http import HttpResponse, StreamingHttpResponse
from fpdf import FPDF
from fpdf.fonts import FontFace
from rest_framework import serializers
from rest_framework.views import APIView

from osticket.models import (
    Attachment,
    Config,
    File,
    FormEntry,
    FormEntryValue,
    FormField,
    Staff,
    Task,
    TaskCdata,
    Thread,
    ThreadEntry,
    ThreadEvent,
    Ticket,
)

from . import content_i18n, fields, files, queues, richtext
from .actions import FLAG_COMBINE, FLAG_LINKED, FLAG_SEPARATE
from .entries import shown
from .i18n import N_, current, formats
from .i18n.current import keep, say, tr
from .mail.text import html_to_text
from .permissions import ticket_permissions
from .views import list_queryset, priorities

CHUNK = 500
PAPERS = {"Letter": "Letter", "Legal": "Legal", "A4": "A4", "A3": "A3"}
# languages whose decimal separator is a comma: a spreadsheet there expects ";" between the cells
SEMICOLON_LANGUAGES = {"bg", "cs", "da", "de", "el", "es", "et", "fi", "fr", "hr", "hu", "id", "it", "lt", "lv", "nb", "nl",
                       "no", "pl", "pt", "ro", "ru", "sk", "sl", "sr", "sv", "tr", "uk", "vi"}
FORMULA = re.compile(r"\A(?:[\x00-\x20]*[=+\-@]|[\t\r\n])")
NAMES = {"M": N_("Message"), "R": N_("Response"), "N": N_("Note")}
EVENTS = (N_("created"), N_("closed"), N_("reopened"), N_("assigned"), N_("released"), N_("transferred"), N_("referred"),
          N_("edited"), N_("overdue"), N_("merged"), N_("linked"), N_("unlinked"), N_("collab"), N_("deleted"), N_("viewed"),
          N_("resent"), N_("login"), N_("logout"), N_("message"), N_("note"))
HEADER_COLOURS = {"M": (195, 217, 255), "R": (255, 224, 179), "N": (255, 255, 224)}


def _local(value, staff: Staff | None):
    """The database holds UTC; agents who chose a time zone see that one."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    if staff is not None and staff.timezone:
        try:
            return value.astimezone(ZoneInfo(staff.timezone))
        except (KeyError, ValueError):
            pass
    return value


def stamp(value, staff: Staff | None = None, seconds: bool = False, plain: bool = False) -> str:
    """A date as text. `seconds` and `plain` (spreadsheets, logs) ignore the custom format of the help desk."""
    if value is None:
        return ""
    value = _local(value, staff)
    if not (seconds or plain) and formats.chosen().get("datetime"):
        request = (current.state() or {}).get("request")
        if text := formats.custom(value, "datetime", formats.locale_of(request)):
            return text
    return value.strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")


def printed(value, staff: Staff | None = None) -> str:
    """A date in a printout: written the way the reader writes dates (spreadsheets keep stamp())."""
    if value is None:
        return ""
    return formats.date_time((current.state() or {}).get("request"), _local(value, staff).replace(second=0, microsecond=0))


def now_text(staff: Staff | None = None) -> str:
    return printed(datetime.now(UTC), staff)


def safe_cell(value) -> str:
    """Text a spreadsheet will not run: a cell that starts like a formula gets a leading apostrophe (as osTicket does)."""
    text = "" if value is None else str(value)
    return "'" + text if FORMULA.match(text) else text


def delimiter(request) -> str:
    asked = request.query_params.get("delimiter")
    if asked in (",", ";"):
        return asked
    first = request.META.get("HTTP_ACCEPT_LANGUAGE", "").split(",")[0].split(";")[0].strip().lower()
    return ";" if first.split("-")[0].split("_")[0] in SEMICOLON_LANGUAGES else ","


# ---- CSV of a ticket list -------------------------------------------------------------------------------------

# the export fields of osTicket (path in the queue's export list -> heading), in the order of the standard export
FIELDS = [("number", N_("Ticket Number")), ("first_message", N_("First Message")), ("created", N_("Date Created")),
          ("cdata__subject", N_("Subject")), ("user__name", N_("From")), ("user__emails__address", N_("From Email")),
          ("cdata__priority", N_("Priority")), ("dept_id", N_("Department")), ("topic_id", N_("Help Topic")), ("source", N_("Source")),
          ("status__id", N_("Current Status")), ("lastupdate", N_("Last Updated")), ("est_duedate", N_("SLA Due Date")),
          ("duedate", N_("Due Date")), ("closed", N_("Closed Date")), ("isoverdue", N_("Overdue")), ("merged", N_("Merged")),
          ("linked", N_("Linked")), ("isanswered", N_("Answered")), ("staff_id", N_("Agent Assigned")), ("team_id", N_("Team Assigned")),
          ("thread_count", N_("Thread Count")), ("reopen_count", N_("Reopen Count")), ("attachment_count", N_("Attachment Count")),
          ("task_count", N_("Task Count"))]
HEADERS = [heading for _, heading in FIELDS]


def counts(tickets: list[Ticket]) -> dict[str, dict[int, int | str]]:
    """Per ticket: messages and responses, attachments, reopenings, tasks and the text of the first message."""
    ids = [t.pk for t in tickets]
    ticket_of = {t.pk: t.object_id for t in Thread.objects.filter(object_id__in=ids, object_type__in=("T", "C"))}
    out: dict[str, dict] = {"threads": {}, "attachments": {}, "reopen": {}, "tasks": {}, "first": {}}
    if ticket_of:
        entry_ticket = {pk: ticket_of[thread_id] for pk, thread_id in
                        ThreadEntry.objects.filter(thread_id__in=ticket_of, type__in=("M", "R")).values_list("pk", "thread_id")}
        for ticket_id in entry_ticket.values():
            out["threads"][ticket_id] = out["threads"].get(ticket_id, 0) + 1
        for entry_id in Attachment.objects.filter(type="H", object_id__in=list(entry_ticket)).values_list("object_id", flat=True):
            ticket_id = entry_ticket[entry_id]
            out["attachments"][ticket_id] = out["attachments"].get(ticket_id, 0) + 1
        firsts = ThreadEntry.objects.filter(thread_id__in=ticket_of, type="M").values("thread_id").annotate(first=Min("pk"))
        for entry in ThreadEntry.objects.filter(pk__in=[row["first"] for row in firsts]):
            out["first"][ticket_of[entry.thread_id]] = html_to_text(entry.body) if entry.format == "html" else entry.body
        for row in (ThreadEvent.objects.filter(thread_id__in=ticket_of, event__name="reopened").values("thread_id")
                    .annotate(n=Count("pk"))):
            out["reopen"][ticket_of[row["thread_id"]]] = row["n"]
    for row in Task.objects.filter(object_id__in=ids, object_type="T").values("object_id").annotate(n=Count("pk")):
        out["tasks"][row["object_id"]] = row["n"]
    return out


def yes(value) -> str:
    return tr("Yes") if value else tr("No")


def custom_values(tickets: list[Ticket], paths: list[str]) -> dict[str, dict[int, str]]:
    """The answers behind the export columns that are custom form fields, as shown to agents."""
    out: dict[str, dict[int, str]] = {}
    standard = {path for path, _ in FIELDS}
    for path in paths:
        field = None if path in standard else queues.custom_field(path)
        if field is None:
            continue
        names = {c["key"]: c["name"] for c in fields._choices(field)}
        found = FormEntryValue.objects.filter(field_id=field.pk, entry__object_type="T",
                                              entry__object_id__in=[t.pk for t in tickets])
        out[path] = {}
        for ticket_id, raw, value_id in found.values_list("entry__object_id", "value", "value_id"):
            out[path][ticket_id] = answer_text(field.type, names, raw, value_id)
    return out


def answer_text(kind: str, names: dict[str, str], raw: str | None, value_id: int | None) -> str:
    if kind == "priority" and value_id:
        return names.get(str(value_id), raw or "")
    if kind == "bool":
        return yes(raw == "1")
    if kind in ("memo", "thread"):
        return html_to_text(raw or "")
    if kind == "choices" and (raw or "").startswith("{"):
        try:
            return ", ".join(str(v) for v in json.loads(raw).values())
        except ValueError:
            return raw
    return names.get(raw or "", raw or "")


def csv_rows(tickets: list[Ticket], staff: Staff, paths: list[str] | None = None):
    """One list of cells per ticket, for the given export paths (default: the standard export)."""
    prio = priorities()
    extra = counts(tickets)
    custom = custom_values(tickets, paths or [])
    for t in tickets:
        cdata = getattr(t, "cdata", None)
        try:
            priority = prio.get(int(cdata.priority)) if cdata and cdata.priority else None
        except ValueError:
            priority = None
        user = t.user
        values = {
            "number": t.number or "", "first_message": extra["first"].get(t.pk, ""), "created": stamp(t.created, staff, True),
            "cdata__subject": (cdata.subject if cdata else "") or "", "user__name": user.name if user else "",
            "user__emails__address": user.default_email.address if user and user.default_email else "",
            "cdata__priority": content_i18n.priority_name(priority) if priority else "", "dept_id": content_i18n.dept_name(t.dept) if t.dept else "",
            "topic_id": content_i18n.topic_name(t.topic) if t.topic else "", "source": tr(t.source or ""),
            "status__id": content_i18n.status_name(t.status) if t.status else "", "lastupdate": stamp(t.lastupdate, staff, True),
            "est_duedate": stamp(t.est_duedate, staff, True), "duedate": stamp(t.duedate, staff, True),
            "closed": stamp(t.closed, staff, True), "isoverdue": yes(t.isoverdue),
            "merged": yes(t.flags & (FLAG_COMBINE | FLAG_SEPARATE)), "linked": yes(t.flags & FLAG_LINKED),
            "isanswered": yes(t.isanswered),
            "staff_id": " ".join(filter(None, [t.staff.firstname, t.staff.lastname])) if t.staff else "",
            "team_id": content_i18n.team_name(t.team) if t.team else "", "thread_count": extra["threads"].get(t.pk, 0),
            "reopen_count": extra["reopen"].get(t.pk, 0), "attachment_count": extra["attachments"].get(t.pk, 0),
            "task_count": extra["tasks"].get(t.pk, 0),
        }
        values["assignee"] = values["staff_id"] or values["team_id"]
        yield [values[path] if path in values else custom.get(path, {}).get(t.pk, "")
               for path in (paths or [p for p, _ in FIELDS])]


class Echo:
    def write(self, value):
        return value


def csv_stream(qs, staff: Staff, sep: str, columns: list[tuple[str, str]] | None = None):
    columns = columns or FIELDS
    paths = [path for path, _ in columns]
    writer = csv.writer(Echo(), delimiter=sep, quoting=csv.QUOTE_MINIMAL)
    yield "\ufeff" + writer.writerow([safe_cell(tr(heading)) for _, heading in columns])
    batch: list[Ticket] = []
    for ticket in qs.iterator(chunk_size=CHUNK):
        batch.append(ticket)
        if len(batch) == CHUNK:
            yield from (writer.writerow([safe_cell(c) if isinstance(c, str) else c for c in row]) for row in csv_rows(batch, staff, paths))
            batch = []
    if batch:
        yield from (writer.writerow([safe_cell(c) if isinstance(c, str) else c for c in row]) for row in csv_rows(batch, staff, paths))


class TicketExport(APIView):
    """GET /tickets/export: the list of GET /tickets (same queue, adv, status, assignee, q and ordering), every page, as
    CSV, with the export columns of the queue when one is given (else the standard ones)."""

    def get(self, request):
        staff = request.user.staff
        qs = list_queryset(staff, request.query_params)
        columns = queues.export_columns(staff, int(request.query_params["queue"])) if request.query_params.get("queue", "").isdigit() else None
        response = StreamingHttpResponse(keep(csv_stream(qs, staff, delimiter(request), columns)), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="Tickets-{datetime.now(UTC):%Y%m%d}.csv"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response


# ---- a ticket as a PDF ----------------------------------------------------------------------------------------

FONT_DIRS = [Path(p) for p in (getattr(settings, "OST_PDF_FONT_DIR", ""), "/usr/share/fonts/truetype/dejavu") if p]


def company_name() -> str:
    return Config.objects.filter(namespace="company", key="name").values_list("value", flat=True).first() or ""


LOGO_HEIGHT = 9  # mm; the header line is at 18


def staff_logo() -> tuple[bytes, int, float] | None:
    """The agent panel logo of Admin Panel > Settings > Company (config `staff_logo_id`), as (bytes, height, width in mm)."""
    from PIL import Image

    value = Config.objects.filter(namespace="core", key="staff_logo_id").values_list("value", flat=True).first()
    file = File.objects.filter(pk=int(value)).first() if value and value.isdigit() else None
    if file is None or file.type not in DRAWABLE:
        return None
    data = files.content(file)
    try:
        width, height = Image.open(io.BytesIO(data)).size
    except Exception:
        return None
    return (data, LOGO_HEIGHT, LOGO_HEIGHT * width / height) if width and height else None


class TicketPDF(FPDF):
    def __init__(self, ticket: Ticket, staff: Staff | None, paper: str, footer_text: str):
        super().__init__(orientation="P", unit="mm", format=PAPERS.get(paper, "Letter"))
        self.ticket, self.staff, self.footer_text = ticket, staff, footer_text
        self.logo = staff_logo()
        self.unicode = self._load_fonts()
        self.set_auto_page_break(auto=True, margin=22)
        self.set_margins(15, 28, 15)
        self.set_title(say("Ticket #%s", ticket.number))
        self.set_creator("osTicket")
        self.add_page()

    def _load_fonts(self) -> bool:
        for folder in FONT_DIRS:
            regular, bold = folder / "DejaVuSans.ttf", folder / "DejaVuSans-Bold.ttf"
            if regular.is_file() and bold.is_file():
                self.add_font("Body", "", str(regular))
                self.add_font("Body", "B", str(bold))
                for style, name, upright in (("I", "Oblique", regular), ("BI", "BoldOblique", bold)):
                    slanted = folder / f"DejaVuSans-{name}.ttf"  # fonts-dejavu-extra; upright without it
                    self.add_font("Body", style, str(slanted if slanted.is_file() else upright))
                return True
        return False

    def font(self, style: str = "", size: int = 10) -> None:
        self.set_font("Body" if self.unicode else "Helvetica", style, size)

    def text_of(self, value) -> str:
        value = "" if value is None else str(value)
        return value if self.unicode else value.encode("latin-1", "replace").decode("latin-1")

    def header(self):
        self.font("B", 11)
        self.set_y(10)
        if self.logo is not None:
            self.image(io.BytesIO(self.logo[0]), x=15, y=8, h=self.logo[1])
            self.set_x(15 + self.logo[2] + 3)
        self.cell(0, 6, self.text_of(company_name()), align="L")
        self.cell(0, 6, self.text_of(now_text(self.staff)), align="R", new_x="LMARGIN", new_y="NEXT")
        self.line(15, 18, self.w - 15, 18)
        self.set_y(24)

    def footer(self):
        self.set_y(-17)
        self.line(15, self.get_y(), self.w - 15, self.get_y())
        self.font("", 8)
        self.cell(0, 8, self.text_of(self.footer_text), align="L")
        self.cell(0, 8, self.text_of(say("Page %s", self.page_no())), align="R")

    def heading(self, text: str, size: int = 14) -> None:
        self.font("B", size)
        self.multi_cell(0, 7, self.text_of(text), new_x="LMARGIN", new_y="NEXT")

    def pairs(self, rows: list[tuple[str, str, str, str]]) -> None:
        self.font("B", 9)
        labels = [self.get_string_width(self.text_of(row[i])) + 4 for row in rows for i in (0, 2)]
        width = min(45, max(26, *labels))  # a translated label is often longer than the English one
        for a, av, b, bv in rows:
            y = self.get_y()
            half = (self.w - 30) / 2
            self.set_fill_color(221, 221, 221)
            for index, (label, value) in enumerate(((a, av), (b, bv))):
                left = 15 + index * half
                self.set_xy(left, y)
                self.font("B", 9)
                self.cell(width, 6, self.text_of(label), fill=True)
                self.font("", 9)
                self.cell(half - width, 6, self.text_of(value)[:60])
            self.set_y(y + 6.5)

    def rich(self, html: str, size: int = 10) -> None:
        """An HTML message body with its bold, lists, tables, links and pictures; plain text if it cannot be drawn."""
        self.font("", size)
        try:
            self.write_html(html, tag_styles=RICH_STYLES)
        except Exception:  # fpdf2 raises on markup it cannot lay out; the printout must still be made
            self.set_x(self.l_margin)
            self.paragraph(html_to_text(html), size)
        self.set_x(self.l_margin)
        self.ln(1)

    def paragraph(self, text: str, size: int = 10) -> None:
        self.font("", size)
        self.multi_cell(0, 5, self.text_of(text), new_x="LMARGIN", new_y="NEXT")


def agent_name(staff) -> str:
    return " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username if staff else ""


def thread_entries(thread: Thread | None, with_notes: bool):
    if thread is None:
        return []
    types = ["M", "R"] + (["N"] if with_notes else [])
    return list(shown().filter(thread=thread, type__in=types).select_related("staff", "user").order_by("created", "pk"))


RICH_STYLES = {"a": FontFace(color=(0, 0, 200), emphasis="UNDERLINE")}
DRAWABLE = {"image/png", "image/jpeg", "image/gif"}
IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
# fpdf2 reads any other link as a place inside the document and refuses to write the file
LOCAL_HREF = re.compile(r"""\shref\s*=\s*(["'])(?!(?:https?|mailto|tel):).*?\1""", re.I | re.S)
IMG_SRC = re.compile(r"""\ssrc\s*=\s*(["'])(.*?)\1""", re.I | re.S)
MAX_IMAGE_PX = 380


def printable_html(entry: ThreadEntry) -> str:
    return printable_body(entry.body or "", "H", entry.pk)


def printable_body(body: str, attachment_type: str, object_id: int) -> str:
    """HTML with only the pictures of its own attachments (inline, as data) left: a printout never fetches anything."""
    from PIL import Image

    inline = {a.file.key: a.file for a in
              Attachment.objects.filter(type=attachment_type, object_id=object_id, inline=1).select_related("file")
              if a.file.type in DRAWABLE}

    def picture(tag: re.Match) -> str:
        src = IMG_SRC.search(tag.group(0))
        key = src.group(2)[4:] if src and src.group(2).lower().startswith("cid:") else ""
        file = inline.get(key)
        if file is None:
            return ""
        data = files.content(file)
        try:
            width = Image.open(io.BytesIO(data)).width
        except Exception:
            return ""
        return f'<img src="data:{file.type};base64,{base64.b64encode(data).decode()}" width="{min(width, MAX_IMAGE_PX)}">'

    return LOCAL_HREF.sub("", IMG_TAG.sub(picture, richtext.clean(body)))


def body_text(entry: ThreadEntry) -> str:
    return html_to_text(entry.body) if entry.format == "html" else (entry.body or "")


def draw_thread(pdf: TicketPDF, thread: Thread | None, staff: Staff | None, with_notes: bool, with_events: bool,
                hide_staff: bool = False) -> None:
    entries = thread_entries(thread, with_notes)
    events = []
    if with_events and thread is not None:
        events = list(ThreadEvent.objects.filter(thread=thread, annulled=0).select_related("event", "staff").order_by("timestamp", "pk"))
    attachments: dict[int, list[Attachment]] = {}
    for a in Attachment.objects.filter(type="H", object_id__in=[e.pk for e in entries]).select_related("file"):
        attachments.setdefault(a.object_id, []).append(a)

    def event_line(event: ThreadEvent) -> None:
        who = event.username or agent_name(event.staff)
        pdf.set_text_color(100, 100, 100)
        pdf.paragraph(f"{printed(event.timestamp, staff)}  {tr(event.event.name) if event.event else ''}  {who}".strip(), 8)
        pdf.set_text_color(0, 0, 0)

    queue = list(events)
    for entry in entries:
        while queue and queue[0].timestamp <= entry.created:
            event_line(queue.pop(0))
        pdf.ln(2)
        pdf.set_fill_color(*HEADER_COLOURS.get(entry.type, (255, 255, 224)))
        pdf.font("B", 9)
        poster = (agent_name(entry.staff) if entry.staff else entry.user.name if entry.user else entry.poster) or entry.poster
        if hide_staff and entry.staff_id:
            poster = tr("Staff")
        pdf.multi_cell(0, 6, pdf.text_of(f"{printed(entry.created, staff)}   {tr(NAMES.get(entry.type, ''))}   {poster}   {entry.title or ''}"[:200]),
                       fill=True, new_x="LMARGIN", new_y="NEXT")
        if entry.format == "html":
            pdf.rich(printable_html(entry), 10)
        else:
            pdf.paragraph(body_text(entry).strip(), 10)
        for a in attachments.get(entry.pk, []):
            if not a.inline:
                pdf.set_text_color(100, 100, 100)
                pdf.paragraph(f"[{a.name or a.file.name}  ({a.file.size} bytes)]", 8)
                pdf.set_text_color(0, 0, 0)
    for event in queue:
        event_line(event)


def ticket_pdf(ticket: Ticket, staff: Staff, paper: str, with_notes: bool, with_events: bool) -> bytes:
    footer = say("Ticket #%s printed by %s on %s", ticket.number, staff.username, now_text(staff))
    pdf = TicketPDF(ticket, staff, paper, footer)
    cdata = getattr(ticket, "cdata", None)
    user = ticket.user
    prio = priorities()
    try:
        priority = content_i18n.priority_name(prio.get(int(cdata.priority))) if cdata and cdata.priority else ""
    except (ValueError, AttributeError):
        priority = ""
    pdf.heading(say("Ticket #%s", ticket.number), 16)
    pdf.pairs([
        (tr("Status"), content_i18n.status_name(ticket.status) if ticket.status else "", tr("Name"), user.name if user else ""),
        (tr("Priority"), priority, tr("Email"), user.default_email.address if user and user.default_email else ""),
        (tr("Department"), content_i18n.dept_name(ticket.dept) if ticket.dept else "", tr("Source"), tr(ticket.source or "")),
        (tr("Created"), printed(ticket.created, staff), tr("Help Topic"), content_i18n.topic_name(ticket.topic) if ticket.topic else ""),
        (tr("Assigned To"), agent_name(ticket.staff) if ticket.staff else (content_i18n.team_name(ticket.team) if ticket.team else ""),
         tr("SLA Plan"), content_i18n.sla_name(ticket.sla) if ticket.sla else ""),
        (tr("Due Date"), printed(ticket.est_duedate, staff), tr("Last Update"), printed(ticket.lastupdate, staff)),
    ])
    for form in fields.listing(ticket, staff, ticket_permissions(staff, ticket))["forms"]:
        pdf.ln(3)
        pdf.heading(form["title"], 11)
        for item in form["fields"]:
            if item["display"] not in ("", None):
                pdf.pairs([(item["label"][:24], str(item["display"]), "", "")])
    pdf.ln(4)
    pdf.heading((cdata.subject if cdata else "") or "", 13)
    draw_thread(pdf, Thread.objects.filter(object_id=ticket.pk, object_type__in=("T", "C")).first(), staff, with_notes, with_events)
    return bytes(pdf.output())


def requester_pdf(ticket: Ticket, paper: str, department: str, sections: list[tuple[str, list[tuple[str, str]]]],
                  *, hide_staff: bool) -> bytes:
    """What the requester may print: no internal notes, assignment, priority or service plan."""
    pdf = TicketPDF(ticket, None, paper, say("Ticket #%s printed on %s", ticket.number, now_text()))
    cdata, user = getattr(ticket, "cdata", None), ticket.user
    pdf.heading(say("Ticket #%s", ticket.number), 16)
    pdf.pairs([
        (tr("Status"), content_i18n.status_name(ticket.status) if ticket.status else "", tr("Name"), user.name if user else ""),
        (tr("Department"), department, tr("Email"), user.default_email.address if user and user.default_email else ""),
        (tr("Created"), printed(ticket.created), tr("Help Topic"), content_i18n.topic_name(ticket.topic) if ticket.topic else ""),
    ])
    for title, rows in sections:
        pdf.ln(3)
        pdf.heading(title, 11)
        for label, value in rows:
            pdf.pairs([(label[:24], value, "", "")])
    pdf.ln(4)
    pdf.heading((cdata.subject if cdata else "") or "", 13)
    draw_thread(pdf, Thread.objects.filter(object_id=ticket.pk, object_type__in=("T", "C")).first(), None, False, False,
                hide_staff)
    return bytes(pdf.output())


def paper_of(request, staff: Staff) -> str:
    asked = request.query_params.get("psize")
    if asked is not None and asked not in PAPERS:
        raise serializers.ValidationError({"psize": [say('Use one of: %s.', ', '.join(PAPERS))]})
    return asked or (staff.default_paper_size if staff.default_paper_size in PAPERS else "Letter")


def flag(request, name: str) -> bool:
    return request.query_params.get(name, "").lower() in ("1", "true", "yes", "on")


def download(name: str, mime: str, data: bytes) -> HttpResponse:
    response = HttpResponse(data, content_type=mime)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


class TicketPrint(APIView):
    """GET /tickets/{id}/print?psize=A4&notes=1&events=1"""

    def get(self, request, ticket_id: int):
        from .ticket_views import visible_ticket

        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        data = ticket_pdf(ticket, staff, paper_of(request, staff), flag(request, "notes"), flag(request, "events"))
        return download(f"Ticket-{safe_name(ticket.number)}.pdf", "application/pdf", data)


# ---- a ticket as a ZIP ----------------------------------------------------------------------------------------

def safe_name(name: str | None) -> str:
    """A file name made of one plain component (no path, no control characters), as TicketZipExporter::archiveFilename."""
    name = re.sub(r"[\x00-\x1f\x7f]", "_", str(name or "")).replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name if name not in ("", ".", "..") else "attachment"


def unique(used: set[str], path: str) -> str:
    candidate, n = path, 1
    stem, dot, ext = path.rpartition(".")
    while candidate in used:
        n += 1
        candidate = f"{stem} ({n}).{ext}" if dot else f"{path} ({n})"
    used.add(candidate)
    return candidate


def thread_attachments(thread: Thread | None):
    if thread is None:
        return []
    ids = list(shown().filter(thread=thread).order_by("created", "pk").values_list("pk", flat=True))
    order = {pk: i for i, pk in enumerate(ids)}
    found = list(Attachment.objects.filter(type="H", object_id__in=ids, inline=0).select_related("file"))
    return sorted(found, key=lambda a: (order[a.object_id], a.pk))


def form_uploads(object_type: str, object_id: int) -> list[Attachment]:
    """The files uploaded to the file fields of the custom forms of a ticket (type "T") or task ("A"): the attachment's owner
    key is crc32("E" + field id + entry id) and the saved answer lists the file ids that belong to it (FileUploadField)."""
    found: list[Attachment] = []
    for entry in FormEntry.objects.filter(object_type=object_type, object_id=object_id).order_by("sort", "pk"):
        for field in FormField.objects.filter(form=entry.form_id, type="files").order_by("sort", "pk"):
            value = FormEntryValue.objects.filter(entry=entry, field=field).values_list("value", flat=True).first()
            try:
                ids = [int(k) for k in json.loads(value or "{}")]
            except (ValueError, TypeError):
                continue
            if ids:
                key = zlib.crc32(f"E{field.pk}{entry.pk}".encode())
                found += Attachment.objects.filter(type="E", object_id=key, file_id__in=ids).select_related("file").order_by("pk")
    return found


def task_pdf(task: Task, staff: Staff, paper: str, with_notes: bool) -> bytes:
    title = TaskCdata.objects.filter(task=task).values_list("title", flat=True).first() or ""
    pdf = TicketPDF(task, staff, paper, say("Task #%s printed by %s on %s", task.number, staff.username, now_text(staff)))
    pdf.heading(say("Task #%s", task.number), 16)
    pdf.pairs([(tr("Status"), tr("Open") if task.flags & 1 else tr("Closed"), tr("Department"), content_i18n.dept_name(task.dept) if task.dept else ""),
               (tr("Created"), printed(task.created, staff), tr("Due Date"), printed(task.duedate, staff)),
               (tr("Assigned To"), agent_name(task.staff) if task.staff else (content_i18n.team_name(task.team) if task.team else ""), "", "")])
    pdf.ln(4)
    pdf.heading(title, 13)
    draw_thread(pdf, Thread.objects.filter(object_id=task.pk, object_type="A").first(), staff, with_notes, False)
    return bytes(pdf.output())


class TicketArchive(APIView):
    """GET /tickets/{id}/archive?notes=1&tasks=1: a PDF of the ticket, its attachments, optionally its tasks."""

    def get(self, request, ticket_id: int):
        from .ticket_views import visible_ticket

        staff = request.user.staff
        ticket = visible_ticket(staff, ticket_id)
        paper = paper_of(request, staff)
        notes, with_tasks = flag(request, "notes"), flag(request, "tasks")
        number = safe_name(ticket.number)
        buffer = io.BytesIO()
        used: set[str] = set()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{number}.pdf", ticket_pdf(ticket, staff, paper, notes, False))
            used.add(f"{number}.pdf")
            thread = Thread.objects.filter(object_id=ticket.pk, object_type__in=("T", "C")).first()
            for a in thread_attachments(thread):
                archive.writestr(unique(used, f"{number}/{safe_name(a.name or a.file.name)}"), files.content(a.file))
            for a in form_uploads("T", ticket.pk):
                archive.writestr(unique(used, f"{number}/{safe_name(a.name or a.file.name)}"), files.content(a.file))
            if with_tasks:
                for task in Task.objects.filter(object_id=ticket.pk, object_type="T").select_related("dept", "staff", "team").order_by("pk"):
                    prefix = f"{number}/tasks/{safe_name(task.number)}"
                    archive.writestr(unique(used, f"{number}/tasks/{safe_name(task.number)}.pdf"), task_pdf(task, staff, paper, notes))
                    task_thread = Thread.objects.filter(object_id=task.pk, object_type="A").first()
                    for a in thread_attachments(task_thread):
                        archive.writestr(unique(used, f"{prefix}/{safe_name(a.name or a.file.name)}"), files.content(a.file))
                    for a in form_uploads("A", task.pk):
                        archive.writestr(unique(used, f"{prefix}/{safe_name(a.name or a.file.name)}"), files.content(a.file))
        return download(f"ticket-{number}.zip", "application/zip", buffer.getvalue())
