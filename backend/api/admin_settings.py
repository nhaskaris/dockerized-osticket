"""The admin Settings screens (class.config.php update*Settings), one group at a time: GET /settings/{group} and PUT with
the values to change. What is not sent keeps its value."""

import html
import ipaddress
import json
import re
import zoneinfo
from pathlib import Path
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework.response import Response

from osticket.models import (
    Config,
    Content,
    Department,
    Email,
    EmailAccount,
    EmailTemplateGroup,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    HelpTopic,
    Queue,
    Schedule,
    Sequence,
    Sla,
    TicketPriority,
    TicketStatus,
)

from .admin_common import AdminView
from .clientip import client_ip
from .languages import describe
from .problems import Problem
from .queues import FLAG_DISABLED

TOPIC_ACTIVE = 0x2


class Field:
    def __init__(self, kind: str, choices=None, required: bool = False, low: int = 0, high: int | None = None):
        self.kind, self.choices, self.required, self.low, self.high = kind, choices, required, low, high


def flag():
    return Field("flag")


def number(low: int = 0, high: int | None = None):
    return Field("number", low=low, high=high)


def pick(choices, required: bool = False):
    return Field("choice", choices=choices, required=required)


def text(required: bool = False):
    return Field("text", required=required)


def pairs(*items):
    return lambda values: [{"id": str(i), "name": n} for i, n in items]


def from_one_to_ten(values):
    return [{"id": str(i), "name": str(i)} for i in range(1, 11)]


def rows(queryset_of, key="pk", none=None):
    def choices(values):
        out = [{"id": "0", "name": none}] if none else []
        return out + [{"id": str(getattr(o, key)), "name": str(getattr(o, "name", "") or "")} for o in queryset_of()]
    return choices


def pages(kind: str):
    return rows(lambda: Content.objects.filter(type=kind, isactive=1).order_by("name"))


def priorities(values):
    return [{"id": str(p.priority_id), "name": p.priority_desc} for p in TicketPriority.objects.order_by("-priority_urgency")]


def open_statuses(values):
    return [{"id": str(s.pk), "name": s.name} for s in TicketStatus.objects.filter(state="open").order_by("sort", "name")]


def active_topics(values):
    topics = HelpTopic.objects.order_by("sort", "topic")
    return [{"id": "0", "name": "None"}] + [{"id": str(t.pk), "name": t.topic} for t in topics if (t.flags or 0) & TOPIC_ACTIVE]


def ticket_queues(values):
    queues = Queue.objects.filter(root="T", staff__isnull=True) | Queue.objects.filter(root="T", staff_id=0)
    return [{"id": str(q.pk), "name": q.title or ""} for q in queues.order_by("sort", "title")]


def emails(values, but: str = ""):
    return [{"id": str(e.pk), "name": f"{e.name} <{e.email}>" if e.name else e.email}
            for e in Email.objects.order_by("email") if str(e.pk) != but]


def alert_emails(values):
    return [{"id": "0", "name": "Use Default System Email"}] + emails(values, but=values.get("default_email_id", ""))


def mail_senders(values):
    accounts = EmailAccount.objects.filter(type="smtp", active=1).select_related("email")
    return [{"id": "0", "name": "None: Use PHP mail function"}] + [
        {"id": str(a.pk), "name": f"{a.email.name} <{a.email.email}>"} for a in accounts if a.email]


def public_departments(values):
    return [{"id": str(d.pk), "name": d.name} for d in Department.objects.filter(ispublic=1).order_by("name")]


def installed_languages() -> list[str]:
    folder = Path(settings.OST_LANGUAGES_DIR)
    return ["en_US"] + sorted(p.stem for p in folder.glob("*.phar") if p.stem != "en_US")


def languages(values):
    return [{"id": code, "name": describe(code)} for code in installed_languages()]


def policies(values):
    out = [{"id": " ", "name": "All Active Policies"}]
    current = {values.get(k) for k in ("agent_passwd_policy", "client_passwd_policy")}
    return out + [{"id": p, "name": p} for p in sorted(current - {None, "", " "})]


NAME_FORMATS = pairs(
    ("first", "First"), ("last", "Last"), ("full", "First Last"), ("legal", "First M. Last"), ("lastfirst", "Last, First"),
    ("formal", "Mr. Last"), ("short", "First L."), ("shortformal", "F. Last"), ("complete", "Mr. First M. Last Sr."),
    ("original", "-- As Entered --"))
AVATARS = pairs(("local.ateam", "Built-In / Oscar's A-Team"), ("gravatar.mm", "Gravatar / Mystery Man"),
                ("gravatar.identicon", "Gravatar / Identicon"), ("gravatar.monsterid", "Gravatar / Monster"),
                ("gravatar.wavatar", "Gravatar / Wavatar"), ("gravatar.retro", "Gravatar / Retro"))


def alerts(prefix: str, *recipients: str) -> dict[str, Field]:
    return {f"{prefix}_active": flag(), **{f"{prefix}_{r}": flag() for r in recipients}}


ALERT_GROUPS = {
    "tickets": {
        "ticket_alert": ("admin", "dept_manager", "dept_members", "acct_manager"),
        "message_alert": ("laststaff", "assigned", "dept_manager", "acct_manager"),
        "note_alert": ("laststaff", "assigned", "dept_manager"),
        "assigned_alert": ("staff", "team_lead", "team_members"),
        "transfer_alert": ("assigned", "dept_manager", "dept_members"),
        "overdue_alert": ("assigned", "dept_manager", "dept_members"),
    },
    "tasks": {
        "task_alert": ("admin", "dept_manager", "dept_members"),
        "task_activity_alert": ("laststaff", "assigned", "dept_manager"),
        "task_assignment_alert": ("staff", "team_lead", "team_members"),
        "task_transfer_alert": ("assigned", "dept_manager", "dept_members"),
        "task_overdue_alert": ("assigned", "dept_manager", "dept_members"),
    },
}
# osTicket saves these without asking for a recipient
NO_RECIPIENT_NEEDED = {"assigned_alert"}


def flags(*names: str) -> dict[str, Field]:
    return {name: flag() for name in names}


GROUPS: dict[str, dict[str, Field]] = {
    "kb": flags("enable_kb", "restrict_kb", "enable_premade"),
    "agents": {
        "agent_name_format": pick(NAME_FORMATS), "agent_avatar": pick(AVATARS), "agent_passwd_policy": pick(policies),
        "staff_max_logins": pick(from_one_to_ten), "staff_login_timeout": pick(from_one_to_ten),
        "staff_session_timeout": number(), "staff_session_max_lifetime": number(), "pw_reset_window": number(low=1),
        **flags("hide_staff_name", "disable_agent_collabs", "allow_pw_reset", "require_agent_2fa", "staff_ip_binding"),
    },
    "users": {
        "client_name_format": pick(NAME_FORMATS), "client_avatar": pick(AVATARS), "client_passwd_policy": pick(policies),
        "client_registration": pick(pairs(("disabled", "Disabled — All users are guests"),
                                          ("public", "Public — Anyone can register"),
                                          ("closed", "Private — Only agents can register users"))),
        "client_max_logins": pick(from_one_to_ten), "client_login_timeout": pick(from_one_to_ten),
        "client_session_timeout": number(), "client_session_max_lifetime": number(),
        **flags("clients_only", "allow_auth_tokens", "client_verify_email"),
    },
    "tasks": {
        "task_number_format": text(required=True),
        "task_sequence_id": pick(rows(lambda: Sequence.objects.order_by("name"), none="Random")),
        "default_task_priority_id": pick(priorities, required=True),
        **{k: v for name, who in ALERT_GROUPS["tasks"].items() for k, v in alerts(name, *who).items()},
    },
    "emails": {
        "default_template_id": pick(rows(lambda: EmailTemplateGroup.objects.filter(isactive=1).order_by("name")), required=True),
        "default_email_id": pick(emails, required=True), "alert_email_id": pick(alert_emails, required=True),
        "default_smtp_id": pick(mail_senders), "admin_email": text(required=True), "reply_separator": text(),
        **flags("verify_email_addrs", "enable_mail_polling", "enable_auto_cron", "strip_quoted_reply", "use_email_priority",
                "accept_unregistered_email", "add_email_collabs", "email_attachments"),
    },
    "tickets": {
        "ticket_number_format": text(required=True),
        "ticket_sequence_id": pick(rows(lambda: Sequence.objects.order_by("name"), none="Random")),
        "default_ticket_status_id": pick(open_statuses, required=True),
        "default_priority_id": pick(priorities, required=True),
        "default_sla_id": pick(rows(lambda: Sla.objects.order_by("name"), none="None")),
        "default_help_topic": pick(active_topics),
        "ticket_lock": pick(pairs((0, "Disabled"), (1, "Lock on view"), (2, "Lock on activity"))),
        "default_ticket_queue": pick(ticket_queues, required=True),
        "max_open_tickets": number(), "min_staff_reply_chars": number(),
        **flags("queue_bucket_counts", "enable_captcha", "collaborator_ticket_visibility", "auto_claim_tickets",
                "auto_refer_closed", "require_topic_to_close", "allow_external_images", "ticket_autoresponder",
                "ticket_notice_active", "message_autoresponder", "message_autoresponder_collabs", "overlimit_notice_active",
                "send_sql_errors", "send_login_errors"),
        **{k: v for name, who in ALERT_GROUPS["tickets"].items() for k, v in alerts(name, *who).items()},
    },
    "system": {
        "isonline": flag(), "helpdesk_url": text(required=True), "helpdesk_title": text(required=True),
        "default_dept_id": pick(public_departments, required=True), "autolock_minutes": number(),
        "max_page_size": pick(pairs(*((i, str(i)) for i in range(5, 51, 5)))),
        "log_level": pick(pairs((0, "None (Disable Logger)"), (3, "DEBUG"), (2, "WARN"), (1, "ERROR"))),
        "log_graceperiod": pick(pairs((0, "Never Purge Logs"), (1, "After 1 month"),
                                      *((i, f"After {i} months") for i in range(2, 13)))),
        "allow_iframes": text(), "embedded_domain_whitelist": text(), "acl": text(),
        "acl_backend": pick(pairs((0, "Disabled"), (1, "All"), (2, "Client Portal"), (3, "Staff Panel"))),
        "header_color": text(), "footer_color": text(), "landing_image_url": text(),
        "default_locale": text(), "default_timezone": text(required=True),
        "date_formats": pick(pairs(("", "Locale Defaults"), ("24", "Locale Defaults, 24-hour Time"), ("custom", "Advanced"))),
        "time_format": text(required=True), "date_format": text(required=True), "datetime_format": text(required=True),
        "daydatetime_format": text(required=True),
        "schedule_id": pick(rows(lambda: Schedule.objects.order_by("name"), none="None")),
        "system_language": pick(languages, required=True), "max_file_size": number(low=1),
        "default_storage_bk": pick(pairs(("D", "In the database"))),
        **flags("force_https", "enable_avatars", "enable_richtext", "files_req_auth"),
    },
    "pages": {name: pick(pages(name.removesuffix("_page_id")), required=True)
              for name in ("landing_page_id", "offline_page_id", "thank-you_page_id")},
}
# the company profile is a form entry, not configuration: setting name -> form field name
COMPANY = {"company_name": "name", "company_website": "website", "company_phone": "phone",
           "company_address": "address"}
ESCAPED = {"helpdesk_url", "helpdesk_title", "allow_iframes", "embedded_domain_whitelist", "acl", "header_color",
           "footer_color", "landing_image_url", "time_format", "date_format", "datetime_format", "daydatetime_format"}
DEFAULTS = {"alert_email_id": "0", "default_smtp_id": "0", "date_formats": "", "acl_backend": "0"}
DOMAIN = re.compile(r"(\*\.)?([a-z0-9-]+\.)+[a-z]{2,}|localhost", re.I)
COLOR = re.compile(r"#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?")


def stored() -> dict[str, str]:
    return dict(Config.objects.filter(namespace="core").values_list("key", "value"))


def write(values: dict[str, str]) -> None:
    now = timezone.now()
    for key, value in values.items():
        if not Config.objects.filter(namespace="core", key=key).update(value=value, updated=now):
            Config.objects.create(namespace="core", key=key, value=value, updated=now)


def escape(value: str) -> str:
    return html.escape(html.unescape(value), quote=False).replace('"', "&quot;")


def shown(name: str, field: Field, config: dict[str, str]):
    raw = config.get(name, DEFAULTS.get(name, ""))
    if field.kind == "flag":
        return raw not in ("", "0")
    return html.unescape(raw) if name in ESCAPED else raw


def parsed(name: str, field: Field, value, values: dict[str, str], errors: dict) -> str | None:
    if field.kind == "flag":
        if not isinstance(value, bool):
            errors[name] = ["Must be true or false"]
            return None
        if name == "force_https":
            return "on" if value else ""
        return "1" if value else "0"
    if value is None:
        value = ""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        errors[name] = ["Not a valid value"]
        return None
    value = str(value) if name.endswith("passwd_policy") else str(value).strip()
    if not value and field.required:
        errors[name] = ["This is required"]
    elif field.kind == "number":
        if not (value.isascii() and value.isdigit() and len(value) <= 12
                and field.low <= int(value) and (field.high is None or int(value) <= field.high)):
            errors[name] = [f"Enter a whole number, {field.low} or more"]
    elif field.kind == "choice":
        if value not in {c["id"] for c in field.choices(values)}:
            errors[name] = ["Select a value from the list"]
    elif len(value) > 1000 or strip_tags(value) != value:
        errors[name] = ["Not a valid value"]
    return value


def check_emails(new, values, request, errors):
    if values.get("strip_quoted_reply") == "1" and not values.get("reply_separator", "").strip():
        errors["reply_separator"] = ["Reply separator is required to strip quoted reply."]
    if address := new.get("admin_email"):
        try:
            validate_email(address)
        except ValidationError:
            errors["admin_email"] = ["Enter a valid email address"]
        else:
            if Email.objects.filter(email__iexact=address).exists():
                errors["admin_email"] = ["Email already setup as system email"]


def check_numbers(new, values, request, errors):
    for name in ("ticket_number_format", "task_number_format"):
        if new.get(name) and "#" not in new[name]:
            errors[name] = ["The number format requires at least one hash character (#)"]


def check_system(new, values, request, errors):
    listed = {name: [v.strip() for v in new.get(name, "").split(",") if v.strip()]
              for name in ("allow_iframes", "embedded_domain_whitelist", "acl")}
    for entry in listed["allow_iframes"]:
        if not DOMAIN.fullmatch((urlparse(entry).hostname if "//" in entry else entry.split(":")[0]) or ""):
            errors["allow_iframes"] = ["Enter comma separated list of urls"]
    if not all(DOMAIN.fullmatch(d) for d in listed["embedded_domain_whitelist"]):
        errors["embedded_domain_whitelist"] = ["Enter comma separated list of domains"]
    try:
        for entry in listed["acl"]:
            ipaddress.ip_address(entry)
    except ValueError:
        errors["acl"] = ["Enter comma separated list of IP addresses"]
    if "acl" in new or "acl_backend" in new:
        addresses = [v.strip() for v in html.unescape(values.get("acl", "")).split(",") if v.strip()]
        panel = values.get("acl_backend", "0")
        if addresses and panel in ("1", "3") and client_ip(request) not in addresses:
            errors["acl"] = ["Cowardly refusing to lock out active administrator"]
        elif not addresses and panel != "0":
            errors["acl"] = ["IP address required when selecting panel"]
    for name in ("header_color", "footer_color"):
        if new.get(name) and not COLOR.fullmatch(new[name]):
            errors[name] = ["Enter a color such as #1a2b3c"]
    for name in ("helpdesk_url", "landing_image_url"):
        url = urlparse(new.get(name, ""))
        if new.get(name) and (url.scheme not in ("http", "https") or not url.netloc):
            errors[name] = ["Enter a full http(s) address"]
    if new.get("default_timezone") and new["default_timezone"] not in zoneinfo.available_timezones():
        errors["default_timezone"] = ["Select a value from the list"]


def check_alerts(group, new, values, errors):
    for name, who in ALERT_GROUPS.get(group, {}).items():
        touched = any(k in new for k in (f"{name}_active", *(f"{name}_{r}" for r in who)))
        if (touched and name not in NO_RECIPIENT_NEEDED and values.get(f"{name}_active") == "1"
                and not any(values.get(f"{name}_{r}") == "1" for r in who)):
            errors[f"{name}_active"] = ["Select recipient(s)"]


CHECKS = {"emails": check_emails, "tickets": check_numbers, "tasks": check_numbers, "system": check_system}


def language_extras(sent: dict, errors: dict) -> dict[str, str]:
    out, installed = {}, installed_languages()
    if "secondary_langs" in sent:
        langs = sent["secondary_langs"]
        if not isinstance(langs, list) or not all(c in installed for c in langs):
            errors["secondary_langs"] = ["Select installed languages"]
        else:
            out["secondary_langs"] = ",".join(dict.fromkeys(langs))
    if "lang_logos" in sent:
        logos = sent["lang_logos"]
        if (not isinstance(logos, dict) or not all(c in installed and isinstance(u, str) for c, u in logos.items())
                or any(u.strip() and urlparse(u.strip()).scheme not in ("http", "https") for u in logos.values())):
            errors["lang_logos"] = ["Give an http(s) address per installed language"]
        else:
            out["lang_logos"] = json.dumps({c: u.strip() for c, u in logos.items() if u.strip()})
    return out


def queue_order(sent: dict, errors: dict) -> dict[int, int]:
    order = sent.get("queue_order", {})
    try:
        return {int(pk): max(0, int(position)) for pk, position in order.items()}
    except (AttributeError, TypeError, ValueError):
        errors["queue_order"] = ["Give a position per queue"]
        return {}


def company_values() -> dict[str, str]:
    stored_values = dict(FormEntryValue.objects.filter(entry__object_type="C").values_list("field__name", "value"))
    return {setting: stored_values.get(name) or "" for setting, name in COMPANY.items()}


def company_changes(sent: dict, errors: dict) -> dict[str, str]:
    out = {}
    for setting, name in COMPANY.items():
        if setting not in sent:
            continue
        value = sent[setting] if sent[setting] is not None else ""
        if not isinstance(value, str) or len(value) > 1000 or strip_tags(value) != value:
            errors[setting] = ["Not a valid value"]
        elif setting == "company_name" and not value.strip():
            errors[setting] = ["This is required"]
        else:
            out[name] = value.strip()
    return out


def write_company(changes: dict[str, str]) -> None:
    form = Form.objects.filter(type="C").first()
    if form is None or not changes:
        return
    now = timezone.now()
    entry = FormEntry.objects.filter(form=form, object_type="C").first() or FormEntry.objects.create(
        form=form, object_id=None, object_type="C", sort=1, created=now, updated=now)
    for field in FormField.objects.filter(form=form, name__in=changes):
        found = FormEntryValue.objects.filter(entry=entry, field=field)
        if not found.update(value=changes[field.name]):
            FormEntryValue.objects.create(entry=entry, field=field, value=changes[field.name], value_id=None)
    entry.updated = now
    entry.save(update_fields=["updated"])


# the e-mail and screen texts the agents and users tabs open in the page editor
TEMPLATE_PAGES = {
    "agents": ("registration-staff", "banner-staff", "pwreset-staff", "email2fa-staff"),
    "users": ("access-link", "banner-client", "pwreset-client", "registration-confirm", "registration-client",
              "registration-thanks"),
}
# the attachment settings of tickets and tasks are those of one field: group -> (form type, field name)
ATTACHMENT_FIELD = {"tickets": ("T", "message"), "tasks": ("A", "description")}


def template_pages(group: str) -> list[dict]:
    wanted = TEMPLATE_PAGES[group]
    found = {p.type: p for p in Content.objects.filter(type__in=wanted, isactive=1).order_by("-pk")}
    return [{"id": p.pk, "type": kind, "notes": (p.notes or "").split(". ")[0], "updated": p.updated}
            for kind in wanted if (p := found.get(kind))]


def queue_list() -> list[dict]:
    shared = list(Queue.objects.filter(root="T").filter(Q(staff__isnull=True) | Q(staff_id=0)).order_by("sort", "title"))
    default = stored().get("default_ticket_queue", "")

    def walk(parent: int, level: int) -> list[dict]:
        out = []
        for q in shared:
            if (q.parent_id or 0) == parent:
                out.append({"id": q.pk, "level": level, "name": q.title or "", "disabled": bool(q.flags & FLAG_DISABLED),
                            "created": q.created, "sort": q.sort, "default": str(q.pk) == default})
                out += walk(q.pk, level + 1)
        return out

    return walk(0, 0)


def attachment_field(group: str) -> dict | None:
    kind, name = ATTACHMENT_FIELD[group]
    field = FormField.objects.filter(form__type=kind, name=name).first()
    return {"form": field.form_id, "field": field.pk} if field else None


def payload(group: str) -> dict:
    config = stored()
    fields = GROUPS[group]
    values = {name: shown(name, field, config) for name, field in fields.items()}
    if group == "system":
        values["secondary_langs"] = [c for c in config.get("secondary_langs", "").split(",") if c]
        try:
            values["lang_logos"] = json.loads(config.get("lang_logos") or "{}") or {}  # PHP writes [] for none
        except ValueError:
            values["lang_logos"] = {}
        values["update_check"] = config.get("update_check") != "no"
    if group == "pages":
        values |= company_values()
    options = {name: field.choices(config) for name, field in fields.items() if field.choices}
    if group == "tickets":
        values["queue_order"] = {str(q.pk): q.sort for q in Queue.objects.filter(root="T")}
    out = {"group": group, "values": values, "options": options}
    if group in TEMPLATE_PAGES:
        out["pages"] = template_pages(group)
    if group in ATTACHMENT_FIELD:
        out["attachment_field"] = attachment_field(group)
    if group == "tickets":
        out["queues"] = queue_list()
    return out


class Settings(AdminView):
    def get(self, request, group):
        return Response(payload(group))

    @transaction.atomic
    def put(self, request, group):
        fields, sent = GROUPS[group], request.data
        if not isinstance(sent, dict):
            raise Problem(400, "bad-request", "Expected an object")
        extras = {"system": ("secondary_langs", "lang_logos", "update_check"), "tickets": ("queue_order",),
                  "pages": tuple(COMPANY)}.get(group, ())
        errors = {name: ["Unknown setting"] for name in sent if name not in fields and name not in extras}
        values = stored()
        new = {}
        # in the order the fields are listed: a list of choices may depend on an earlier value
        for name, field in fields.items():
            if name in sent and (value := parsed(name, field, sent[name], values, errors)) is not None:
                new[name] = values[name] = value
        if check := CHECKS.get(group):
            check(new, values, request, errors)
        check_alerts(group, new, values, errors)
        order = queue_order(sent, errors) if group == "tickets" else {}
        more = language_extras(sent, errors) if group == "system" else {}
        company = company_changes(sent, errors) if group == "pages" else {}
        if "update_check" in sent and group == "system":
            more["update_check"] = "yes" if sent["update_check"] is True else "no"
        if errors:
            raise Problem(422, "invalid", "Unable to update settings", errors=errors)
        write({k: escape(v) if k in ESCAPED else v for k, v in new.items()} | more)
        write_company(company)
        for pk, position in order.items():
            Queue.objects.filter(pk=pk, root="T").update(sort=position)
        return Response(payload(group))
