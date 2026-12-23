"""The signed-in agent's own profile: GET/PATCH /me/profile and PUT /me/avatar (PHP: profile, profilesave, profileavatar).

Stored the way osTicket stores it: most settings are columns of the staff row, a few are rows of the config table
under the namespace ``staff.<id>``, and the avatar code is a key of the JSON in ``staff.extra``."""

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime
from zoneinfo import available_timezones

from babel import Locale, UnknownLocaleError
from babel.localedata import locale_identifiers
from django.conf import settings
from django.http import HttpResponse
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Attachment, Config, Email, File, Queue, Staff

from . import files, richtext
from . import languages as languages_of
from .mail.domain import accepts_mail
from .phone import format_phone
from .problems import Problem

PAPERS = ("Letter", "Legal", "A4", "A3")
QUEUE_PUBLIC = 0x0001  # CustomQueue::FLAG_PUBLIC
AVATAR_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ01234567890_="
PHONE_STRIP = re.compile(r"[()\-.+ \u00a0]+")
CODE = re.compile(r"^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,4})?$")

# the settings that live in the config table: key -> default when the agent never saved one
CONFIG_DEFAULTS = {
    "datetime_format": "",
    "default_from_name": "",
    "thread_view_order": "desc",
    "default_ticket_queue_id": "0",
    "reply_redirect": "Ticket",
    "img_att_view": "download",
    "editor_spacing": "single",
}


def agent_config(staff: Staff) -> dict[str, str]:
    stored = dict(Config.objects.filter(namespace=f"staff.{staff.pk}").values_list("key", "value"))
    return {key: stored.get(key, default) for key, default in CONFIG_DEFAULTS.items()}


SIGNATURE_PICTURES = "/api/v1/me/signature/pictures/"
STAFF_ATTACHMENT = "S"
CID = re.compile(r"""\bcid:([\w.-]+)""", re.I)


def viewable_signature(html: str) -> str:
    """The stored signature shows its pictures as cid:<file key>; point them at the picture download."""
    return CID.sub(lambda m: SIGNATURE_PICTURES + m.group(1), richtext.clean(html))


def signature_pictures(html: str) -> list[File]:
    keys = CID.findall(html or "")
    return list(File.objects.filter(key__in=keys, type__in=files.INLINE_IMAGES)) if keys else []


def keep_signature_pictures(staff: Staff, html: str, tokens: list[str]) -> None:
    """The pictures the signature shows are attached to the agent, so that they are not cleared away as orphans."""
    used = set(CID.findall(html))
    rows = Attachment.objects.filter(type=STAFF_ATTACHMENT, object_id=staff.pk)
    rows.exclude(file__key__in=used).delete()
    have = set(rows.values_list("file_id", flat=True))
    for file in dict.fromkeys(files.by_tokens(tokens)):
        if file.pk not in have and file.key in used and file.type in files.INLINE_IMAGES:
            Attachment.objects.create(object_id=staff.pk, type=STAFF_ATTACHMENT, file=file, name=None, inline=1, lang=None)


class SignaturePicture(APIView):
    """A picture of the signed-in agent's own signature."""

    def get(self, request, key: str):
        found = next((f for f in signature_pictures(request.user.staff.signature) if f.key == key), None)
        if found is None:
            raise Problem(404, "not-found", "No such picture")
        response = HttpResponse(files.content(found), content_type=found.type)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "sandbox"
        return response


def locale_choices(language: str) -> list[dict]:
    """The regional variants of the enabled languages, named in the agent's own language."""
    wanted = {code.split("_")[0].lower() for code in configured_languages()}
    try:
        shown = Locale.parse((language or "en_US").replace("-", "_"))
    except (ValueError, UnknownLocaleError):
        shown = Locale("en")
    out = []
    for code in sorted(locale_identifiers()):
        if code.split("_")[0] not in wanted:
            continue
        name = Locale.parse(code).get_display_name(shown)
        if name and len(code) <= 16:
            out.append({"code": code, "name": name})
    return sorted(out, key=lambda x: x["name"].casefold())


def extra_of(staff: Staff) -> dict:
    try:
        value = json.loads(staff.extra) if staff.extra else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def avatar_source() -> tuple[str, str]:
    raw = Config.objects.filter(namespace="core", key="agent_avatar").values_list("value", flat=True).first()
    source, _, mode = (raw or "gravatar.mm").partition(".")
    return source, mode


def avatar_url(staff: Staff) -> str:
    source, mode = avatar_source()
    email = (staff.email or "").lower()
    if source == "gravatar":
        return f"https://www.gravatar.com/avatar/{hashlib.md5(email.encode(), usedforsecurity=False).hexdigest()}?s=80&d={mode}"
    if source == "local":
        code = extra_of(staff).get("avatar") or email
        uid = hashlib.md5(str(code).encode(), usedforsecurity=False).hexdigest()
        return f"{settings.OST_ROOT_PATH}avatar.php?uid={uid}&mode={mode or 'ateam'}"
    return ""  # another avatar source (a plugin): the classic panel draws it


def system_page_size() -> int:
    raw = Config.objects.filter(namespace="core", key="max_page_size").values_list("value", flat=True).first()
    return int(raw) if raw and raw.isdigit() and int(raw) else 25


def profile_payload(staff: Staff) -> dict:
    cfg = agent_config(staff)
    return {
        "id": staff.pk,
        "username": staff.username,
        "firstname": staff.firstname or "",
        "lastname": staff.lastname or "",
        "email": staff.email or "",
        "phone": format_phone(staff.phone),
        "phone_ext": staff.phone_ext or "",
        "mobile": format_phone(staff.mobile),
        "signature": viewable_signature(staff.signature or ""),
        "on_vacation": bool(staff.onvacation),
        "avatar": {"url": avatar_url(staff), "changeable": avatar_source()[0] == "local"},
        "page_size": staff.max_page_size or system_page_size(),
        "auto_refresh_rate": staff.auto_refresh_rate,
        "default_from_name": cfg["default_from_name"],
        "default_queue": int(cfg["default_ticket_queue_id"] or 0) or None,
        "thread_order": cfg["thread_view_order"],
        "default_signature": staff.default_signature_type or "none",
        "paper_size": staff.default_paper_size or "none",
        "reply_redirect": cfg["reply_redirect"],
        "image_attachments": cfg["img_att_view"],
        "editor_spacing": cfg["editor_spacing"],
        "timezone": staff.timezone or "",
        "datetime_format": cfg["datetime_format"],
        "language": staff.lang or "",
        "locale": staff.locale or "",
        "can_change_password": staff.backend in (None, "", "local"),
        "must_change_password": bool(staff.change_passwd),
    }


def options_payload(staff: Staff) -> dict:
    queues = Queue.objects.filter(root="T").exclude(title=None)
    visible = [q for q in queues if q.flags & QUEUE_PUBLIC or q.staff_id == staff.pk]
    titles = {q.pk: q.title for q in queues}

    def full_name(q) -> str:
        parent = titles.get(q.parent_id) if q.parent_id else None
        return f"{parent} / {q.title}" if parent else q.title

    languages = sorted(configured_languages())
    return {
        "queues": [{"id": q.pk, "name": full_name(q)} for q in sorted(visible, key=full_name)],
        "languages": [{"code": c, "name": languages_of.describe(c)} for c in languages] if len(languages) > 1 else [],
        "paper_sizes": list(PAPERS),
        "timezones": sorted(available_timezones()),
        "system_page_size": system_page_size(),
        "locales": locale_choices(staff.lang or ""),
        "hide_staff_name": (Config.objects.filter(namespace="core", key="hide_staff_name").values_list("value", flat=True).first()
                            or "0") != "0",
    }


def configured_languages() -> set[str]:
    values = dict(Config.objects.filter(namespace="core", key__in=("system_language", "secondary_langs"))
                  .values_list("key", "value"))
    codes = {values.get("system_language") or "en_US"}
    codes |= {c.strip() for c in (values.get("secondary_langs") or "").split(",") if c.strip()}
    return codes


class ProfileInput(serializers.Serializer):
    firstname = serializers.CharField(max_length=32)
    lastname = serializers.CharField(max_length=32)
    email = serializers.EmailField(max_length=255)
    phone = serializers.CharField(max_length=24, allow_blank=True)
    phone_ext = serializers.CharField(max_length=6, allow_blank=True)
    mobile = serializers.CharField(max_length=24, allow_blank=True)
    signature = serializers.CharField(allow_blank=True, max_length=60000, trim_whitespace=False)
    on_vacation = serializers.BooleanField()
    page_size = serializers.IntegerField(min_value=0, max_value=200)
    auto_refresh_rate = serializers.IntegerField(min_value=0, max_value=3600)
    default_from_name = serializers.CharField(max_length=64, allow_blank=True)
    default_queue = serializers.IntegerField(min_value=1, allow_null=True)
    thread_order = serializers.ChoiceField(choices=["asc", "desc"], allow_blank=True)
    default_signature = serializers.ChoiceField(choices=["none", "mine", "dept"])
    paper_size = serializers.ChoiceField(choices=list(PAPERS))
    reply_redirect = serializers.ChoiceField(choices=["Ticket", "Queue"])
    image_attachments = serializers.ChoiceField(choices=["inline", "download"])
    editor_spacing = serializers.ChoiceField(choices=["single", "double"])
    timezone = serializers.CharField(max_length=64, allow_blank=True)
    datetime_format = serializers.CharField(max_length=64, allow_blank=True)
    language = serializers.CharField(max_length=16, allow_blank=True)
    locale = serializers.CharField(max_length=16, allow_blank=True)
    signature_uploads = serializers.ListField(child=serializers.CharField(max_length=200), required=False, max_length=20)

    def __init__(self, *args, staff: Staff, **kwargs):
        super().__init__(*args, **kwargs)
        self.staff = staff

    @staticmethod
    def _plain(value: str) -> str:
        return re.sub(r"<[^>]*>", "", value).strip()

    def validate_firstname(self, value):
        value = self._plain(value)
        if not value:
            raise serializers.ValidationError("First name is required.")
        return value

    def validate_lastname(self, value):
        value = self._plain(value)
        if not value:
            raise serializers.ValidationError("Last name is required.")
        return value

    def validate_email(self, value):
        value = value.strip()
        if not accepts_mail(value):
            raise serializers.ValidationError("Enter a valid email address.")
        if Email.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("This address is already in use as a system email.")
        if Staff.objects.filter(email__iexact=value).exclude(pk=self.staff.pk).exists():
            raise serializers.ValidationError("This address is used by another agent.")
        return value

    def _phone(self, value: str) -> str:
        value = value.strip()
        digits = PHONE_STRIP.sub("", value)
        if value and not (digits.isdigit() and 7 <= len(digits) <= 16):
            raise serializers.ValidationError("Enter a valid phone number.")
        return format_phone(value)  # as Staff::updateProfile() stores it

    validate_phone = validate_mobile = _phone

    def validate_phone_ext(self, value):
        return value.strip()

    def validate_signature(self, value):
        value = value.replace(SIGNATURE_PICTURES, "cid:")
        return "" if richtext.is_blank(value) and "<img" not in value else richtext.clean(value)

    def validate_timezone(self, value):
        if value and value not in available_timezones():
            raise serializers.ValidationError("Unknown time zone.")
        return value

    def validate_locale(self, value):
        if value and not CODE.match(value):
            raise serializers.ValidationError("Unknown locale.")
        return value

    def validate_language(self, value):
        if value and value not in configured_languages():
            raise serializers.ValidationError("This language is not enabled.")
        return value

    def validate_default_queue(self, value):
        if value is not None and not Queue.objects.filter(pk=value, root="T").exists():
            raise serializers.ValidationError("No such queue.")
        return value

    def validate(self, attrs):
        signature = attrs.get("signature", self.staff.signature)
        if attrs.get("default_signature", self.staff.default_signature_type) == "mine" and not signature:
            raise serializers.ValidationError({"default_signature": ["You do not have a signature."]})
        return attrs


STAFF_COLUMNS = {
    "firstname": "firstname", "lastname": "lastname", "email": "email", "phone": "phone", "phone_ext": "phone_ext",
    "mobile": "mobile", "signature": "signature", "on_vacation": "onvacation", "page_size": "max_page_size",
    "auto_refresh_rate": "auto_refresh_rate", "default_signature": "default_signature_type",
    "paper_size": "default_paper_size", "timezone": "timezone", "language": "lang", "locale": "locale",
}
CONFIG_KEYS = {
    "default_from_name": "default_from_name", "default_queue": "default_ticket_queue_id",
    "thread_order": "thread_view_order", "reply_redirect": "reply_redirect",
    "image_attachments": "img_att_view", "editor_spacing": "editor_spacing", "datetime_format": "datetime_format",
}


def save_config(staff: Staff, values: dict[str, str], now) -> None:
    namespace = f"staff.{staff.pk}"
    for key, value in values.items():
        updated = Config.objects.filter(namespace=namespace, key=key).update(value=value, updated=now)
        if not updated:
            Config.objects.create(namespace=namespace, key=key, value=value, updated=now)


class Profile(APIView):
    def get(self, request):
        staff = request.user.staff
        return Response({**profile_payload(staff), "options": options_payload(staff)})

    def patch(self, request):
        staff = request.user.staff
        data = ProfileInput(data=request.data, partial=True, staff=staff)
        data.is_valid(raise_exception=True)
        changes = dict(data.validated_data)
        uploads = changes.pop("signature_uploads", [])
        if not changes:
            raise serializers.ValidationError("Nothing to change.")
        now = datetime.now(UTC)
        columns = {STAFF_COLUMNS[k]: v for k, v in changes.items() if k in STAFF_COLUMNS}
        if columns:
            Staff.objects.filter(pk=staff.pk).update(updated=now, **columns)
        config = {CONFIG_KEYS[k]: ("0" if v is None else str(v)) for k, v in changes.items() if k in CONFIG_KEYS}
        if config:
            save_config(staff, config, now)
        if "signature" in changes:
            keep_signature_pictures(staff, changes["signature"], uploads)
        return Response(profile_payload(Staff.objects.get(pk=staff.pk)))


class Avatar(APIView):
    def put(self, request):
        staff = request.user.staff
        if avatar_source()[0] != "local":
            raise Problem(409, "avatar-not-changeable", "The avatar of this system comes from an outside service and cannot be changed here.")
        extra = extra_of(staff)
        extra["avatar"] = "".join(secrets.choice(AVATAR_CHARS) for _ in range(21))
        Staff.objects.filter(pk=staff.pk).update(extra=json.dumps(extra, separators=(",", ":")), updated=datetime.now(UTC))
        staff.extra = json.dumps(extra)
        return Response({"url": avatar_url(staff), "changeable": True})
