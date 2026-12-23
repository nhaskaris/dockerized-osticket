"""Translations of what an administrator writes: help topics, forms and their fields, list items and site pages
(CustomDataTranslation). Phrases are shown in the language of the request; without one the original stays."""

import hashlib
from contextvars import ContextVar
from types import SimpleNamespace

from django.db.models import Q

from osticket.models import Translation

PAGE_TEXT = "page.name:body"
_request: ContextVar[dict | None] = ContextVar("content_language", default=None)


class LanguageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _request.set({"request": request})
        try:
            return self.get_response(request)
        finally:
            _request.reset(token)


def tag(subject: str, object_id: int) -> str:
    """_H(): the last 16 characters of the md5 of "<subject>.<id>"."""
    return hashlib.md5(f"{subject}.{object_id}".encode(), usedforsecurity=False).hexdigest()[-16:]


def _phrases() -> dict[str, str]:
    """Every translated phrase for the language of this request, read once."""
    state = _request.get()
    if state is None:
        return {}
    if "phrases" not in state:
        request = state["request"]
        staff = None
        if not request.path_info.startswith("/api/v1/portal"):
            staff = getattr(getattr(request, "user", None), "staff", None)
        from .translations import choose_language  # late: this module is imported by almost every screen

        shim = SimpleNamespace(query_params=request.GET, META=request.META)
        wanted = choose_language(shim, staff).replace("-", "_").lower()
        base = wanted.split("_")[0]
        rows = Translation.objects.filter(Q(lang__iexact=wanted) | Q(lang__iexact=base) | Q(lang__istartswith=base + "_"),
                                          type="phrase").values_list("object_hash", "text", "lang")
        rank = {wanted: 2, base: 1}
        found = sorted(rows, key=lambda row: rank.get(row[2].lower(), 0))
        state["phrases"] = {tag: text for tag, text, _ in found if text}
    return state["phrases"]


def phrase(subject: str, object_id: int, original: str) -> str:
    """`subject` is what _H() hashes with the id: "topic.name", "field.label", "listitem.value" ..."""
    found = _phrases()
    return found.get(tag(subject, object_id), original) if found else original


def topic_name(topic) -> str:
    return phrase("topic.name", topic.pk, topic.topic)


def form_title(form) -> str:
    return phrase("form.title", form.pk, form.title)


def form_instructions(form) -> str:
    return phrase("form.instructions", form.pk, form.instructions or "")


def status_name(status) -> str:
    return phrase("status.value", status.pk, status.name)


def page_text(page, lang: str) -> dict:
    from . import kb_files

    return kb_files.localized(kb_files.tag(PAGE_TEXT, page.pk), lang, {"name": page.name, "body": page.body})
