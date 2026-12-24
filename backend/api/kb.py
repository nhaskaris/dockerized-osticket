"""The agent side of the knowledge base: categories and articles (class.category.php, class.faq.php)."""

from types import SimpleNamespace

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.html import strip_tags

from osticket.models import Attachment, Faq, FaqCategory, FaqTopic, HelpTopic, StaffDeptAccess

from . import content_i18n, kb_files, richtext
from .directory import has_perm, invalid
from .exports import TicketPDF, now_text, printable_body, stamp
from .mail.text import html_to_text
from .problems import Problem

MANAGE = "faq.manage"
INTERNAL, PUBLIC, FEATURED = 0, 1, 2
VISIBILITY = {INTERNAL: "Internal", PUBLIC: "Public", FEATURED: "Featured"}
CATEGORY_VISIBILITY = {INTERNAL: "Private", PUBLIC: "Public", FEATURED: "Featured"}
TOPIC_ACTIVE = 0x2
SEARCH_LIMIT = 200
FAQ_TEXT, CATEGORY_TEXT = "faq.q:a", "category.c:d"


def can_manage(staff) -> bool:
    return has_perm(staff, MANAGE)


def faq_base(pk: int) -> str:
    return f"/api/v1/kb/faqs/{pk}"


def find_category(pk: int) -> FaqCategory:
    category = FaqCategory.objects.filter(pk=pk).first()
    if category is None:
        raise Problem(404, "not-found", "Unknown or invalid FAQ category")
    return category


def find_faq(pk: int) -> Faq:
    faq = Faq.objects.filter(pk=pk).select_related("category").first()
    if faq is None:
        raise Problem(404, "not-found", "Unknown or invalid FAQ article")
    return faq


# ---- help topics ---------------------------------------------------------------------------------------------

def topic_names() -> dict[int, str]:
    topics = {t.pk: t for t in HelpTopic.objects.all()}

    def full(topic, seen=()):
        parent = topics.get(topic.topic_pid_id)
        if parent is None or parent.pk in seen:
            return content_i18n.topic_name(topic)
        return f"{full(parent, (*seen, topic.pk))} / {content_i18n.topic_name(topic)}"

    return {pk: full(t) for pk, t in topics.items() if (t.flags or 0) & TOPIC_ACTIVE}


def staff_topics(staff) -> set[int] | None:
    """Staff::getTopicNames(): None means every topic."""
    if has_perm(staff, "visibility.departments"):
        return None
    depts = set(StaffDeptAccess.objects.filter(staff_id=staff.pk).values_list("dept_id", flat=True))
    depts |= {staff.dept_id} - {None}
    if not depts:
        return None
    topics = {t.pk: t for t in HelpTopic.objects.all() if (t.flags or 0) & TOPIC_ACTIVE}
    seen = set()
    for topic in topics.values():
        open_to_me = topic.ispublic or not topic.dept_id or topic.dept_id in depts
        parent = topics.get(topic.topic_pid_id)
        if parent and not parent.ispublic and parent.dept_id and parent.dept_id not in depts:
            open_to_me = False
        if open_to_me:
            seen.add(topic.pk)
    return seen


def _visible(faqs: list[Faq], mine: set[int] | None) -> list[Faq]:
    """An article filed under help topics is hidden from an agent who has none of them."""
    if mine is None:
        return faqs
    linked: dict[int, set[int]] = {}
    for faq_id, topic_id in FaqTopic.objects.filter(faq_id__in=[f.pk for f in faqs]).values_list("faq_id", "topic_id"):
        linked.setdefault(faq_id, set()).add(topic_id)
    return [f for f in faqs if f.pk not in linked or linked[f.pk] & mine]


# ---- reading -------------------------------------------------------------------------------------------------

def full_names() -> dict[int, str]:
    rows = {c.pk: c for c in FaqCategory.objects.all()}

    def full(category, seen=()):
        parent = rows.get(category.category_pid_id)
        if parent is None or parent.pk in seen:
            return category.name or ""
        return f"{full(parent, (*seen, category.pk))} / {category.name or ''}"

    return {pk: full(c) for pk, c in rows.items()}


def is_published(faq: Faq) -> bool:
    return faq.ispublished != INTERNAL and bool(faq.category and faq.category.ispublic)


def faq_rows(staff, faqs: list[Faq], lang: str, *, excerpt: bool = False) -> list[dict]:
    names = full_names()
    with_files = set(Attachment.objects.filter(type="F", inline=0, object_id__in=[f.pk for f in faqs])
                     .values_list("object_id", flat=True))
    out = []
    for faq in faqs:
        text = kb_files.localized(kb_files.tag(FAQ_TEXT, faq.pk), lang, {"question": faq.question, "answer": faq.answer})
        row = {"id": faq.pk, "question": text["question"], "visibility": VISIBILITY.get(faq.ispublished, ""),
               "published": is_published(faq), "attachments": faq.pk in with_files, "updated": stamp(faq.updated, staff),
               "category": {"id": faq.category_id, "name": names.get(faq.category_id, "")} if faq.category_id else None}
        if excerpt:
            plain = " ".join(html_to_text(text["answer"]).split())
            row["excerpt"] = plain if len(plain) <= 170 else plain[:169] + "…"
        out.append(row)
    return out


def category_row(staff, category: FaqCategory, counts: dict[int, int], names: dict[int, str], lang: str) -> dict:
    text = kb_files.localized(kb_files.tag(CATEGORY_TEXT, category.pk), lang,
                              {"name": category.name or "", "description": category.description})
    children = FaqCategory.objects.filter(category_pid=category.pk).values_list("pk", flat=True)
    return {"id": category.pk, "name": text["name"], "full_name": names.get(category.pk, ""),
            "description": richtext.show(text["description"] or ""),
            "visibility": CATEGORY_VISIBILITY.get(category.ispublic, ""), "public": category.ispublic,
            "articles": counts.get(category.pk, 0) + sum(counts.get(c, 0) for c in children),
            "updated": stamp(category.updated, staff), "parent": category.category_pid_id or None}


def article_counts() -> dict[int, int]:
    return dict(Faq.objects.values_list("category_id").annotate(n=Count("pk")))


def search_q(q: str) -> Q:
    return (Q(question__icontains=q) | Q(answer__icontains=q) | Q(keywords__icontains=q)
            | Q(category__name__icontains=q) | Q(category__description__icontains=q))


def overview(staff, *, lang: str, q: str = "", topic: int = 0, category: int = 0) -> dict:
    """The knowledge base page: search results, one category, or the home page."""
    mine, names, counts = staff_topics(staff), full_names(), article_counts()
    topics = topic_names()
    used = dict(FaqTopic.objects.values_list("topic_id").annotate(n=Count("faq_id")))
    out: dict = {"can": {"manage": can_manage(staff)}, "filters": {
        "total": sum(counts.values()),
        "categories": sorted(({"id": pk, "name": names[pk], "count": n} for pk, n in counts.items() if pk in names),
                             key=lambda c: c["name"].lower()),
        "topics": sorted(({"id": pk, "name": topics[pk], "count": n} for pk, n in used.items()
                          if pk in topics and (mine is None or pk in mine)), key=lambda t: t["name"].lower())}}
    ordered = Faq.objects.select_related("category")
    if q or topic:
        faqs = ordered.order_by("question", "pk")
        if category:
            faqs = faqs.filter(category_id=category)
        if topic:
            faqs = faqs.filter(pk__in=FaqTopic.objects.filter(topic_id=topic).values("faq_id"))
        if q:
            faqs = faqs.filter(search_q(q))
        return {**out, "mode": "search", "articles": faq_rows(staff, _visible(list(faqs[:SEARCH_LIMIT]), mine), lang)}
    if category:
        found = find_category(category)
        row = category_row(staff, found, counts, names, lang)
        row["children"] = [category_row(staff, c, counts, names, lang)
                           for c in FaqCategory.objects.filter(category_pid=found.pk).order_by("name")]
        faqs = _visible(list(ordered.filter(category_id=found.pk).order_by("question", "pk")), mine)
        return {**out, "mode": "category", "category": row, "articles": faq_rows(staff, faqs, lang, excerpt=True)}
    cards = []
    for top in FaqCategory.objects.filter(Q(category_pid__isnull=True) | Q(category_pid=0)).order_by("name"):
        row = category_row(staff, top, counts, names, lang)
        row["children"] = [category_row(staff, c, counts, names, lang)
                           for c in FaqCategory.objects.filter(category_pid=top.pk).order_by("name")]
        latest = _visible(list(ordered.filter(category_id=top.pk).order_by("-updated", "-pk")[:25]), mine)[:3]
        row["top"] = [{"id": r["id"], "question": r["question"]} for r in faq_rows(staff, latest, lang)]
        cards.append(row)
    recent = _visible(list(ordered.order_by("-updated", "-pk")[:30]), mine)[:6]
    return {**out, "mode": "home", "categories": cards, "recent": faq_rows(staff, recent, lang)}


def faq_page(staff, pk: int, lang: str) -> dict:
    faq = find_faq(pk)
    text = kb_files.localized(kb_files.tag(FAQ_TEXT, faq.pk), lang, {"question": faq.question, "answer": faq.answer})
    topics = topic_names()
    linked = FaqTopic.objects.filter(faq_id=faq.pk).values_list("topic_id", flat=True)
    return {
        "id": faq.pk, "question": text["question"],
        "answer": richtext.show(kb_files.viewable(text["answer"], kb_files.FAQ, faq.pk, faq_base(faq.pk))),
        "category": {"id": faq.category_id, "name": full_names().get(faq.category_id, ""),
                     "public": bool(faq.category.ispublic)} if faq.category else None,
        "visibility": VISIBILITY.get(faq.ispublished, ""), "ispublished": faq.ispublished,
        "published": is_published(faq), "updated": stamp(faq.updated, staff),
        "attachments": kb_files.listed(kb_files.FAQ, faq.pk, faq_base(faq.pk)),
        "topics": [{"id": t, "name": topics[t]} for t in linked if t in topics],
        "can": {"manage": can_manage(staff)},
    }


def faq_form(staff, pk: int | None) -> dict:
    names = full_names()
    mine = staff_topics(staff)
    topics = topic_names()
    out: dict = {
        "categories": sorted(({"id": c.pk, "name": f"{names[c.pk]} ({'Public' if c.ispublic else 'Private'})"}
                              for c in FaqCategory.objects.all()), key=lambda c: c["name"].lower()),
        "topics": sorted(({"id": t, "name": n} for t, n in topics.items() if mine is None or t in mine),
                         key=lambda t: t["name"].lower()),
        "languages": kb_files.languages(), "values": None,
    }
    if pk:
        faq = find_faq(pk)
        base = faq_base(faq.pk)
        trans = kb_files.translations(kb_files.tag(FAQ_TEXT, faq.pk))
        out["values"] = {
            "id": faq.pk, "question": faq.question, "answer": kb_files.viewable(faq.answer, kb_files.FAQ, faq.pk, base),
            "notes": richtext.clean(faq.notes or ""), "category": faq.category_id, "visibility": faq.ispublished,
            "topics": list(FaqTopic.objects.filter(faq_id=faq.pk).values_list("topic_id", flat=True)),
            "files": kb_files.listed(kb_files.FAQ, faq.pk, base), "translations": trans,
        }
    return out


# ---- writing -------------------------------------------------------------------------------------------------

@transaction.atomic
def save_faq(staff, faq: Faq | None, data: dict) -> Faq:
    """FAQ::update(). Without `faq` a new article; otherwise only what was sent changes."""
    new = faq is None
    now = timezone.now()
    if new:
        faq = Faq(ispublished=INTERNAL, keywords=" ", notes="", answer="", question="", created=now)
    if new or "question" in data:
        question = strip_tags(data.get("question") or "").strip()
        if not question:
            raise invalid("question", "Question required")
        if len(question) > 255:
            raise invalid("question", "Question is too long")
        if Faq.objects.filter(question__iexact=question).exclude(pk=faq.pk).exists():
            raise invalid("question", "Question already exists")
        faq.question = question
    if new or "category" in data:
        category = FaqCategory.objects.filter(pk=data.get("category") or 0).first()
        if category is None:
            raise invalid("category", "Category is required")
        faq.category = category
    if new or "answer" in data:
        answer = data.get("answer") or ""
        faq.answer = richtext.clean(answer) if new else kb_files.stored(answer, kb_files.FAQ, faq.pk, faq_base(faq.pk))
        if richtext.is_blank(faq.answer) and "<img" not in faq.answer:
            raise invalid("answer", "FAQ answer is required")
    if "visibility" in data:
        faq.ispublished = data["visibility"]
    if "notes" in data:
        faq.notes = richtext.clean(data["notes"] or "")
    faq.updated = now
    faq.save()
    if "topics" in data:
        wanted = set(data["topics"])
        if wanted - set(HelpTopic.objects.filter(pk__in=wanted).values_list("pk", flat=True)):
            raise invalid("topics", "Unknown help topic")
        FaqTopic.objects.filter(faq_id=faq.pk).delete()
        for topic_id in sorted(wanted):
            FaqTopic.objects.create(faq_id=faq.pk, topic_id=topic_id)
    if {"answer", "new_files", "keep_files"} & set(data):
        kb_files.save(kb_files.FAQ, faq.pk, [faq.answer], data.get("new_files") or [], data.get("keep_files"))
    if data.get("translations"):
        kb_files.save_translations(kb_files.tag(FAQ_TEXT, faq.pk), data["translations"], ("question", "answer"), staff)
    return faq


@transaction.atomic
def delete_faq(faq: Faq) -> None:
    FaqTopic.objects.filter(faq_id=faq.pk).delete()
    kb_files.delete(kb_files.FAQ, faq.pk)
    faq.delete()


@transaction.atomic
def save_category(staff, category: FaqCategory | None, data: dict) -> FaqCategory:
    new = category is None
    now = timezone.now()
    if new:
        category = FaqCategory(ispublic=INTERNAL, notes="", description="", name="", created=now)
    if "parent" in data:
        parent = data["parent"]
        if parent:
            found = find_category(parent)
            if found.pk == category.pk or found.category_pid_id:
                raise invalid("parent", "A category can only be placed under a top-level category")
            if not new and FaqCategory.objects.filter(category_pid=category.pk).exists():
                raise invalid("parent", "A category with sub-categories has to stay at the top")
            category.category_pid = found
        else:
            category.category_pid = None
    if new or "name" in data or "parent" in data:
        name = strip_tags(data.get("name", category.name) or "").strip()
        if len(name) < 3:
            raise invalid("name", "Name is too short. 3 chars minimum" if name else "Category name is required")
        if len(name) > 125:
            raise invalid("name", "Name is too long")
        same = FaqCategory.objects.filter(name__iexact=name).exclude(pk=category.pk)
        pid = category.category_pid_id
        same = same.filter(category_pid=pid) if pid else same.filter(Q(category_pid__isnull=True) | Q(category_pid=0))
        if same.exists():
            raise invalid("name", "Category already exists")
        category.name = name
    if new or "description" in data:
        category.description = richtext.clean(data.get("description") or "")
        if richtext.is_blank(category.description):
            raise invalid("description", "Category description is required")
    if "visibility" in data:
        category.ispublic = data["visibility"]
    if "notes" in data:
        category.notes = richtext.clean(data["notes"] or "")
    category.updated = now
    category.save()
    if data.get("translations"):
        kb_files.save_translations(kb_files.tag(CATEGORY_TEXT, category.pk), data["translations"],
                                   ("name", "description"), staff)
    return category


@transaction.atomic
def delete_category(category: FaqCategory) -> None:
    """The articles go with it; sub-categories move to the top (PHP would leave them unreachable)."""
    for faq in Faq.objects.filter(category_id=category.pk):
        delete_faq(faq)
    FaqCategory.objects.filter(category_pid=category.pk).update(category_pid=None)
    category.delete()


# ---- print ---------------------------------------------------------------------------------------------------

def faq_pdf(staff, faq: Faq, paper: str, lang: str) -> bytes:
    text = kb_files.localized(kb_files.tag(FAQ_TEXT, faq.pk), lang, {"question": faq.question, "answer": faq.answer})
    pdf = TicketPDF(SimpleNamespace(number=faq.pk), staff, paper, f"Printed by {staff.username} on {now_text(staff)}")
    pdf.set_title(text["question"])
    pdf.heading(text["question"], 15)
    pdf.ln(2)
    pdf.rich(printable_body(text["answer"], kb_files.FAQ, faq.pk))
    return bytes(pdf.output())
