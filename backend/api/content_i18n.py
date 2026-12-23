"""Translations of what an administrator writes: help topics, forms and their fields, list items and site pages
(CustomDataTranslation). Phrases are shown in the language of the request; without one the original stays."""

import hashlib

from django.db.models import Q

from osticket.models import Translation

from .i18n import N_, current, resolve
from .i18n.current import tr

PAGE_TEXT = "page.name:body"
PRIORITIES = {"Low": N_("Low priority"), "Normal": N_("Normal priority"), "High": N_("High priority"),
              "Emergency": N_("Emergency priority")}


def tag(subject: str, object_id: int) -> str:
    """_H(): the last 16 characters of the md5 of "<subject>.<id>"."""
    return hashlib.md5(f"{subject}.{object_id}".encode(), usedforsecurity=False).hexdigest()[-16:]


def _phrases() -> dict[str, str]:
    """Every translated phrase for the language of this request, read once."""
    state = current.state()
    if state is None:
        return {}
    if "phrases" not in state:
        wanted = resolve.for_request(state["request"]).replace("-", "_").lower()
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


def phrase_in(lang: str, subject: str, object_id: int, original: str) -> str:
    """The same for a language that is not the request's: an e-mail's."""
    if not lang:
        return original
    wanted = lang.replace("-", "_").lower()
    base = wanted.split("_")[0]
    found = {row[0].lower(): row[1] for row in Translation.objects.filter(type="phrase", object_hash=tag(subject, object_id))
             .values_list("lang", "text") if row[1]}
    return found.get(wanted) or found.get(base) or next((v for k, v in found.items() if k.split("_")[0] == base), original)


def topic_name(topic) -> str:
    return phrase("topic.name", topic.pk, topic.topic)


def dept_name(dept) -> str:
    return phrase("dept.name", dept.pk, dept.name)


def team_name(team) -> str:
    return phrase("team.name", team.pk, team.name)


def sla_name(sla) -> str:
    return phrase("sla.name", sla.pk, sla.name)


def priority_name(priority) -> str:
    """The four that come with osTicket are translated with the program; a renamed one stays as written."""
    key = PRIORITIES.get(priority.priority_desc)
    if key is None:
        return priority.priority_desc
    return priority.priority_desc if (found := tr(key)) == key else found


def form_title(form) -> str:
    return phrase("form.title", form.pk, form.title)


def form_instructions(form) -> str:
    return phrase("form.instructions", form.pk, form.instructions or "")


def status_name(status) -> str:
    return phrase("status.value", status.pk, status.name)


def page_text(page, lang: str) -> dict:
    from . import kb_files

    return kb_files.localized(kb_files.tag(PAGE_TEXT, page.pk), lang, {"name": page.name, "body": page.body})
