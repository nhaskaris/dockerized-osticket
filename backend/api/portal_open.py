"""Opening a ticket from the portal: the help topics, their fields, the bot check and Ticket::create() for "Web"."""

import hashlib
import hmac
import io
import secrets

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont
from rest_framework import serializers, status
from rest_framework.response import Response

from osticket.models import (
    Config,
    Content,
    Department,
    Form,
    FormField,
    HelpTopic,
    Sla,
    Thread,
    ThreadEntry,
    Ticket,
    TicketPriority,
    TicketStatus,
    User,
    UserEmail,
)

from . import (
    actions,
    content_i18n,
    create,
    directory,
    fields,
    files,
    filters,
    plugins,
    portal_fields,
    richtext,
    webhooks,
)
from . import permissions as perm
from . import sla as sla_module
from .admin_common import validated
from .create import USER_FORM_ID, org_for_domain
from .directory import invalid
from .i18n.current import say
from .kb import topic_names
from .mail import autoreply
from .mail.notices import company, config, system_actor
from .mail.render import NameValue, render
from .portal import PortalView, core, language, switched_on, visitor
from .portal_account import Limit
from .portal_tickets import uploads
from .problems import Problem
from .users import _copy, clean_email, clean_name

CAPTCHA_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CAPTCHA_SESSION = "captcha"


def public_topics() -> list[HelpTopic]:
    return [t for t in HelpTopic.objects.filter(ispublic=1, not_selectable=0).order_by("sort", "topic") if (t.flags or 0) & create.TOPIC_ACTIVE]


def _need_sign_in(who) -> str:
    """Where a login is required, a guest cannot open tickets."""
    if not switched_on("clients_only"):
        return ""
    if core("client_registration", "public") == "disabled":
        return "lookup"
    return "login" if who is None or who.guest else ""


def _captcha_digest(nonce: str, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"captcha:{nonce}:{code.upper()}".encode(), hashlib.sha256).hexdigest()[:48]


class Captcha(PortalView):
    """A picture of a code; the session keeps only its keyed digest."""

    def get(self, request):
        code = "".join(secrets.choice(CAPTCHA_LETTERS) for _ in range(5))
        nonce = secrets.token_hex(8)
        request.session[CAPTCHA_SESSION] = [nonce, _captcha_digest(nonce, code)]
        image = Image.new("RGB", (150, 48), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=30)
        for index, letter in enumerate(code):
            draw.text((12 + index * 26, 4 + secrets.randbelow(10)), letter, fill=(20, 40, 90), font=font)
        for _ in range(6):
            points = [(secrets.randbelow(150), secrets.randbelow(48)) for _ in range(2)]
            draw.line(points, fill=(110, 130, 170), width=1)
        out = io.BytesIO()
        image.save(out, "PNG")
        return HttpResponse(out.getvalue(), content_type="image/png")


def _check_captcha(request, given: str) -> None:
    if not given:
        raise invalid("captcha", "Enter text shown on the image")
    nonce, digest = request.session.pop(CAPTCHA_SESSION, None) or ("", "")
    if not digest or not hmac.compare_digest(digest, _captcha_digest(nonce, given)):
        raise invalid("captcha", "Invalid - Please try again!")
    # a code works once, also for a client that kept the old cookie
    if not Config.objects.get_or_create(namespace="portal.captcha", key=digest, defaults={"value": "1", "updated": timezone.now()})[1]:
        raise invalid("captcha", "Invalid - Please try again!")


def _file_rules() -> dict:
    return {"max": files.max_size(), "types": files.allowed_types()}


class Options(PortalView):
    def get(self, request):
        who = visitor(request)
        names = topic_names()
        return Response({
            "topics": [{"id": t.pk, "name": names.get(t.pk, t.topic)} for t in public_topics()],
            "need": _need_sign_in(who),
            "contact": [] if who else [portal_fields.info(f) for f in portal_fields.shown(USER_FORM_ID)],
            "captcha": who is None and switched_on("enable_captcha"),
            "rich_text": switched_on("enable_richtext", "1"),
            "default_topic": int(core("default_help_topic") or 0),
            "files": _file_rules(),
        })


def _ticket_forms(topic: HelpTopic) -> list[Form]:
    main = Form.objects.filter(type="T").order_by("pk").first()
    return ([main] if main else []) + create.topic_forms(topic)


def _public_topic(topic_id) -> HelpTopic:
    topic = next((t for t in public_topics() if str(t.pk) == str(topic_id)), None)
    if topic is None:
        raise Problem(404, "not-found", "No such help topic")
    return topic


def _subject(topic: HelpTopic) -> tuple[bool, FormField | None]:
    """A topic may switch off the ticket form's summary; a field named "subject" on its own form then takes its place."""
    off = create.disabled_fields(topic)
    main = Form.objects.filter(type="T").order_by("pk").first()
    if main is None or not FormField.objects.filter(form=main, name="subject", pk__in=off.get(main.pk, [])).exists():
        return False, None
    return True, next((field for form in create.topic_forms(topic) for field in portal_fields.shown(form.pk)
                       if field.name == "subject" and field.pk not in off.get(form.pk, [])
                       and field.flags & portal_fields.CLIENT_EDIT), None)


class TopicForm(PortalView):
    """The fields a help topic adds; subject and message are answered separately, the page draws them itself."""

    def get(self, request, topic_id: int):
        topic = _public_topic(topic_id)
        off = create.disabled_fields(topic)
        groups, core_fields = [], {"subject": None, "message": None}
        for form in _ticket_forms(topic):
            listed = []
            for field in portal_fields.shown(form.pk):
                if field.pk in off.get(form.pk, []):
                    continue
                if form.type == "T" and field.name in core_fields:
                    core_fields[field.name] = portal_fields.info(field)
                elif field.name not in ("email", "name", "subject", "message", "priority") and (field.type in fields.KINDS or field.type == "files"):
                    listed.append(portal_fields.info(field))
            for field in FormField.objects.filter(form=form, type="thread") if form.type == "T" else []:
                core_fields["message"] = core_fields["message"] or {"key": str(field.pk), "label": content_i18n.phrase("field.label", field.pk, field.label)}
            if listed:
                groups.append({"title": content_i18n.form_title(form),
                               "instructions": richtext.clean(content_i18n.form_instructions(form)), "fields": listed})
        if own := _subject(topic)[1]:
            core_fields["subject"] = portal_fields.info(own)
        return Response({"groups": groups, **core_fields})


class OpenInput(serializers.Serializer):
    topic_id = serializers.IntegerField(required=False, min_value=0, default=0)
    subject = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    html = serializers.CharField(required=False, allow_blank=True, max_length=200_000, default="")
    text = serializers.CharField(required=False, allow_blank=True, max_length=100_000, default="")
    fields = serializers.JSONField(required=False, default=dict)
    name = serializers.CharField(required=False, allow_blank=True, max_length=128, default="")
    email = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    contact = serializers.JSONField(required=False, default=dict)
    captcha = serializers.CharField(required=False, allow_blank=True, max_length=10, default="")


def _guest_user(email: str, name: str, contact: dict) -> User:
    """The owner of an address already on file is used as is: a visitor does not rewrite somebody's record."""
    if found := UserEmail.objects.filter(address__iexact=email).select_related("user").first():
        return found.user
    stored = portal_fields.read(USER_FORM_ID, contact, partial=False)
    now = timezone.now()
    user = User.objects.create(org=org_for_domain(email), default_email=None, status=0, name=name, created=now, updated=now)
    user.default_email = UserEmail.objects.create(user=user, flags=0, address=email)
    user.save()
    directory.add_entry(USER_FORM_ID, "U", user.pk, stored)
    _copy(user, stored)
    return user


def _field_uploads(request, topic: HelpTopic) -> dict:
    """The `field-<id>` parts, stored, for the upload fields this topic shows."""
    off = create.disabled_fields(topic)
    out = {}
    for form in _ticket_forms(topic):
        for field in portal_fields.shown(form.pk):
            if field.type == "files" and field.pk not in off.get(form.pk, []):
                out[str(field.pk)] = portal_fields.store_parts(request, field)
    return out


def open_ticket(request) -> Response:
    who = visitor(request)
    if _need_sign_in(who):
        raise Problem(401, "not-signed-in", "Authentication Required")
    if who and who.must_change_password:
        raise Problem(403, "password-change-required", "You must change your password first.")
    data = validated(OpenInput, request)
    given, contact = data["fields"] or {}, data["contact"] or {}
    if not isinstance(given, dict) or not isinstance(contact, dict):
        raise invalid("fields", "Expected an object")
    sent = uploads(request)
    topic = next((t for t in public_topics() if t.pk == data["topic_id"]), None)
    if topic is None:
        raise invalid("topic_id", "Select a Help Topic")
    replaced, own = _subject(topic)
    subject = data["subject"].strip()
    if own:
        if not subject and portal_fields.required(own):
            raise invalid(str(own.pk), say('%s is required', content_i18n.phrase('field.label', own.pk, own.label)))
        given = given | {str(own.pk): subject}
    elif not subject and not replaced:
        raise invalid("subject", "Issue Summary is required")
    # as osTicket does: a ticket without a summary is named after its help topic
    subject = subject or webhooks.topic_name(topic)[:255]
    rich = bool(data["html"]) and switched_on("enable_richtext", "1")
    body = richtext.clean(data["html"]) if rich else actions.plain_body(data["text"])
    if (richtext.is_blank(body) if rich else not body) and not sent:
        raise invalid("message", "Message cannot be empty")
    if who is None:
        email, name = clean_email(data["email"]), clean_name(data["name"])
        limit = Limit(request, "open-ticket")
        limit.check()
        plugins.sign_in_check(request, "guest_ticket", email)
        if switched_on("enable_captcha"):
            _check_captcha(request, data["captcha"].strip())
        limit.strike()
    with transaction.atomic(), webhooks.held():
        user = who.user if who else _guest_user(email, name, contact)
        given = given | _field_uploads(request, topic)
        ticket = _create(request, user, topic, subject, body, rich, given, sent)
    out = {"id": ticket.pk, "number": ticket.number, "signed_in": who is not None}
    if who is None:
        out["thanks"] = _thanks(request, ticket)
    return Response(out, status=status.HTTP_201_CREATED)


def _create(request, user: User, topic: HelpTopic, subject: str, body: str, rich: bool, given: dict, sent: list) -> Ticket:
    system = system_actor()
    address = user.default_email.address if user.default_email else ""
    off = create.disabled_fields(topic)
    subject = plugins.check("ticket.before_create", subject=subject, message=body, requester_name=user.name,
                            requester_email=address, source="Web", topic=topic.topic).subject.strip()[:255] or subject
    seen = {"name": user.name, "email": address, "subject": subject, "body": body.strip()}
    for form in _ticket_forms(topic):
        for field, text in create._form_values(form, given, off.get(form.pk, ()), client=True):
            if field.type != "files":
                seen[f"field.{field.pk}"] = text
    outcome = filters.evaluate(seen, address, topic_id=topic.pk)
    values = outcome.values
    limit = int(config("max_open_tickets", "0") or 0)
    if limit and Ticket.objects.filter(user=user, status__state="open").count() >= limit:
        raise Problem(403, "too-many-tickets", "You've reached the maximum open tickets allowed.")
    if values.get("topic"):
        topic = HelpTopic.objects.filter(pk=values["topic"]).first() or topic
    dept = Department.objects.filter(pk=values["department"]).first() if values.get("department") else None
    dept = dept or (topic.dept if topic.dept_id else None) or Department.objects.get(pk=int(core("default_dept_id", "1")))
    default_status = int(core("default_ticket_status_id", "1"))
    state = TicketStatus.objects.filter(pk=values.get("status") or topic.status_id or default_status).first() \
        or TicketStatus.objects.get(pk=default_status)
    chosen = next((given[str(f.pk)] for f in FormField.objects.filter(name="priority", form__type="T")
                   if f in portal_fields.shown(f.form_id) and f.flags & portal_fields.CLIENT_EDIT and str(given.get(str(f.pk), "")).isdigit()),
                  None)
    priority = TicketPriority.objects.filter(pk=values.get("priority") or chosen or 0).first() \
        or (topic.priority if topic.priority_id else None) or TicketPriority.objects.get(pk=int(core("default_priority_id", "2")))
    trump = values.get("sla") or topic.sla_id
    plan = (Sla.objects.filter(pk=trump).first() if trump else None) or (dept.sla if dept.sla_id else None) \
        or (topic.sla if topic.sla_id else None) or Sla.objects.filter(pk=int(core("default_sla_id", "0") or 0)).first()
    ip = request.META.get("REMOTE_ADDR", "")[:64]
    now = timezone.now()
    ticket = Ticket.objects.create(
        number=create.new_number(topic), user=user, user_email=None, status=state, dept=dept, sla=plan, topic=topic, staff=None,
        team=None, email=None, lock=None, flags=0, sort=0, ip_address=ip, source="Web", source_extra=None, isoverdue=False,
        isanswered=False, duedate=None, est_duedate=None, created=now, updated=now, lastupdate=now)
    sla_module.update_est_due_date(ticket)
    thread = Thread.objects.create(object_id=ticket.pk, object_type="T", created=now)
    create.store_forms(ticket, subject, priority, topic, given, now, client=True)
    actions.log_event(ticket, system, "created", username=user.name, user_id=user.pk)
    create.add_org_collaborators(ticket, thread, user, system, now)
    first = ThreadEntry.objects.create(
        thread=thread, pid_id=None, staff=None, user=user, type=ThreadEntry.MESSAGE, flags=create.ORIGINAL_MESSAGE,
        poster=user.name[:128], source="Web", title=subject[:255], body=body or "-", format="html" if rich else "text",
        ip_address=ip, created=now, updated=now)
    files.attach(first.pk, [files.store(u.name, u.read(), u.content_type) for u in sent])
    thread.lastmessage = now
    thread.save()
    create.log_filter_events(ticket, system, outcome)
    if state.state == "open":
        create._default_assignment(ticket, system, {perm.ASSIGN}, values, topic, user.org)
    respond = values.get("autorespond", True) and not topic.noautoresp
    if values.get("canned") and create._canned_reply(ticket, first, system, values["canned"], ip, mail={} if respond else None):
        respond = False
    ticket = Ticket.objects.get(pk=ticket.pk)
    webhooks.send("ticket.created", ticket, first)
    if respond:
        actions.after_commit(lambda: autoreply.new_ticket(ticket, first, {}))
    actions.notify_staff("new_ticket", ticket, system, first)
    actions.after_commit(lambda: autoreply.filter_emails(outcome, ticket, user.name, address))
    actions.after_commit(lambda: autoreply.check_open_limit(ticket, user, send_notice=respond))
    return ticket


def _thanks(request, ticket: Ticket) -> str:
    """The thank-you page of the help topic, else the site's."""
    page_id = (ticket.topic.page_id if ticket.topic else 0) or int(core("thank-you_page_id") or 0)
    page = Content.objects.filter(pk=page_id).first() if page_id else None
    page = page or Content.objects.filter(type="thank-you", isactive=1).first()
    if page is None:
        return ""
    scope = {"company": company(), "ticket": {"id": ticket.pk, "number": ticket.number or "",
                                              "name": NameValue(ticket.user.name if ticket.user else "")}}
    return richtext.clean(render(content_i18n.page_text(page, language(request))["body"], scope, is_html=True))
