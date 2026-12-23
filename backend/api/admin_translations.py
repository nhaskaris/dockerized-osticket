"""The Translations section of the department, help topic, form, list and page screens (CustomDataTranslation)."""

from django.db import transaction
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers
from rest_framework.response import Response

from osticket.models import (
    Content,
    Department,
    Form,
    FormField,
    HelpTopic,
    List,
    ListItem,
    Sla,
    Team,
    TicketStatus,
    Translation,
)

from . import kb_files, richtext
from .admin_common import AdminView, validated
from .content_i18n import PAGE_TEXT
from .directory import invalid
from .problems import Problem

PAGE_FILES = "P"


def _item(subject: str, object_id: int, label: str, source: str, rich: bool = False) -> dict:
    return {"key": f"{subject}.{object_id}", "label": label, "source": source, "rich": rich}


def _find(model, pk: int):
    found = model.objects.filter(pk=pk).first()
    if found is None:
        raise Problem(404, "not-found", "Unknown or invalid ID")
    return found


def items(kind: str, pk: int) -> list[dict]:
    if kind == "help-topic":
        topic = _find(HelpTopic, pk)
        return [_item("topic.name", topic.pk, "Name", topic.topic)]
    if kind == "department":
        dept = _find(Department, pk)
        return [_item("dept.name", dept.pk, "Name", dept.name)]
    if kind == "team":
        team = _find(Team, pk)
        return [_item("team.name", team.pk, "Name", team.name)]
    if kind == "sla":
        sla = _find(Sla, pk)
        return [_item("sla.name", sla.pk, "Name", sla.name)]
    if kind == "form":
        form = _find(Form, pk)
        out = [_item("form.title", form.pk, "Title", form.title or "")]
        if form.instructions:
            out.append(_item("form.instructions", form.pk, "Instructions", form.instructions, True))
        for field in FormField.objects.filter(form=form).order_by("sort", "pk"):
            out.append(_item("field.label", field.pk, "Label", field.label or ""))
            if field.hint:
                out.append(_item("field.hint", field.pk, "Help Text", field.hint, True))
        return out
    if kind == "list":
        row = _find(List, pk)
        if row.type == "ticket-status":
            return [_item("status.value", s.pk, "Item", s.name) for s in TicketStatus.objects.order_by("sort", "pk")]
        return [_item("listitem.value", i.pk, "Item", i.value)
                for i in ListItem.objects.filter(list=row).order_by("sort", "value", "pk")]
    raise Problem(404, "not-found", "Unknown or invalid ID")


def _page(pk: int) -> Content:
    return _find(Content, pk)


def _page_base(pk: int) -> str:
    return f"/api/v1/pages/{pk}"


def current(kind: str, pk: int) -> list[dict]:
    languages = kb_files.languages()["others"]
    if kind == "page":
        page = _page(pk)
        stored = kb_files.translations(kb_files.tag(PAGE_TEXT, page.pk))
        out = []
        for part, label, rich in (("name", "Name", False), ("body", "Page Body", True)):
            source = getattr(page, part) or ""
            values = {code: stored.get(code, {}).get(part) or "" for code in languages}
            if rich:
                source = kb_files.viewable(source, PAGE_FILES, page.pk, _page_base(page.pk))
                values = {code: kb_files.viewable(text, PAGE_FILES, page.pk, _page_base(page.pk)) if text else ""
                          for code, text in values.items()}
            out.append(_item(f"page.{part}", page.pk, label, source, rich) | {"values": values})
        return out
    found = items(kind, pk)
    tags = {kb_files.tag(*item["key"].rsplit(".", 1)): item for item in found}
    for item in found:
        item["values"] = dict.fromkeys(languages, "")
    by_code = {code.lower(): code for code in languages}
    for row in Translation.objects.filter(type="phrase", object_hash__in=list(tags)):
        if code := by_code.get(row.lang.lower()):
            tags[row.object_hash]["values"][code] = row.text
    return found


def _write(tag: str, kind: str, lang: str, text: str, staff, flags: int = 0) -> None:
    rows = Translation.objects.filter(type=kind, object_hash=tag, lang__iexact=lang)
    if not text:
        rows.delete()
        return
    row = rows.first()
    if row is None:
        row = Translation(type=kind, object_hash=tag, lang=lang, revision=1 if kind == "article" else None, flags=flags)
    elif row.text == text:
        return
    row.text, row.agent_id, row.updated = text, staff.pk, timezone.now()
    row.save()


def _clean(text: str, rich: bool) -> str:
    if rich:
        return "" if richtext.is_blank(text) else richtext.clean(text)
    return strip_tags(text).strip()


@transaction.atomic
def save(kind: str, pk: int, sent: dict, staff) -> None:
    """{key: {language: text}}; an empty text removes the translation."""
    languages = kb_files.languages()["others"]
    known = {item["key"]: item for item in current(kind, pk)}
    for key, texts in sent.items():
        if key not in known or not isinstance(texts, dict):
            raise invalid("values", "Unknown text")
        if any(code not in languages or not isinstance(text, str) for code, text in texts.items()):
            raise invalid("values", "Not a language of the help desk")
    if kind == "page":
        tag = kb_files.tag(PAGE_TEXT, pk)
        stored = kb_files.translations(tag)
        for code in languages:
            data = dict(stored.get(code, {}))
            for key, texts in sent.items():
                if code not in texts:
                    continue
                part = "name" if key.startswith("page.name") else "body"
                text = _clean(texts[code], part == "body")
                data[part] = kb_files.stored(text, PAGE_FILES, pk, _page_base(pk)) if part == "body" and text else text
            _write(tag, "article", code, kb_files.encode(data) if any(data.values()) else "", staff, kb_files.COMPLEX)
        return
    for key, texts in sent.items():
        for code, text in texts.items():
            _write(kb_files.tag(*key.rsplit(".", 1)), "phrase", code, _clean(text, known[key]["rich"]), staff)


class TranslationInput(serializers.Serializer):
    values = serializers.DictField()


class ContentTranslations(AdminView):
    def get(self, request, kind: str, pk: int):
        return Response({"languages": kb_files.languages()["others"], "items": current(kind, pk)})

    def put(self, request, kind: str, pk: int):
        save(kind, pk, validated(TranslationInput, request)["values"], request.user.staff)
        return self.get(request, kind, pk)
