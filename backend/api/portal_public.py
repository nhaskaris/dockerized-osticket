"""The public pages of the support portal: what every page needs, the home page, site pages and the knowledge base
(client-api.php and include/client/api/kb.php)."""

import json
import re
import unicodedata

from django.conf import settings
from django.db.models import Count
from django.http import HttpResponse, HttpResponseRedirect
from django.middleware.csrf import get_token
from rest_framework.response import Response

from osticket.models import Attachment, Content, Faq, FaqCategory, FaqTopic, File

from . import files, issues, kb, kb_files, richtext
from .i18n import formats
from .kb import CATEGORY_TEXT, FAQ_TEXT
from .mail.notices import company as company_values
from .mail.text import html_to_text
from .portal import PortalView, core, language, online, switched_on, visitor
from .problems import Problem
from .translations import Translations
from .users import display_name, email_of

PAGE_FILES = "P"
BASE = "/api/v1/portal"
FEATURED = 2  # Faq.ispublished and FaqCategory.ispublic
PAGE_TEXT = "page.name:body"


def published():
    """Articles a visitor may read: not internal, in a category that is not private."""
    return Faq.objects.exclude(ispublished=0).filter(category__ispublic__gt=0).select_related("category")


def knowledge_base_open(request) -> bool:
    user = visitor(request)
    return switched_on("enable_kb") and not (switched_on("restrict_kb") and user is None)


def has_kb(request) -> bool:
    return knowledge_base_open(request) and published().exists()


def require_kb(request) -> None:
    if not has_kb(request):
        raise Problem(404, "not-found", "Page Not Found")


def question(faq: Faq, lang: str) -> str:
    return kb_files.localized(kb_files.tag(FAQ_TEXT, faq.pk), lang, {"question": faq.question})["question"]


def category_text(category: FaqCategory, lang: str) -> dict:
    return kb_files.localized(kb_files.tag(CATEGORY_TEXT, category.pk), lang,
                              {"name": category.name or "", "description": category.description or ""})


def slug(name: str) -> str:
    """Format::slugify(): letters lose their accents, anything else becomes a dash."""
    plain = "".join(c for c in unicodedata.normalize("NFD", name or "") if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "-", plain).strip("-").lower() or "n-a"


def site_pages():
    return Content.objects.filter(type="other", isactive=1)


def page_content(page: Content, lang: str, base: str) -> tuple[str, str]:
    text = kb_files.localized(kb_files.tag(PAGE_TEXT, page.pk), lang, {"name": page.name, "body": page.body})
    return text["name"], richtext.show(kb_files.viewable(text["body"], PAGE_FILES, page.pk, base))


def sidebar(request, lang: str) -> dict:
    faqs = [{"id": f.pk, "question": question(f, lang)}
            for f in published().filter(ispublished=FEATURED).order_by("pk")[:5]] if knowledge_base_open(request) else []
    pages = [{"slug": slug(p.name), "name": page_content(p, lang, "")[0]} for p in site_pages().order_by("name")]
    return {"faqs": faqs, "pages": pages}


class PortalTranslations(Translations):
    authentication_classes: list = []


class Session(PortalView):
    """What every page needs: the visitor, the menu, the look. Also hands out the CSRF token."""

    offline_ok = True

    def get(self, request):
        company = company_values().get("name", "")
        registration = core("client_registration", "public")
        login_required = switched_on("clients_only")
        lang = language(request)
        return Response({
            "offline": not online(), "title": core("helpdesk_title") or "Support Ticket System", "company": company,
            "logo": f"{BASE}/logo", "header_color": core("header_color", "#004976"),
            "footer_color": core("footer_color", "#004976"), "csrf": get_token(request._request), "user": user_info(visitor(request)),
            "language": lang, "languages": kb_files.languages(), "date_formats": formats.chosen(),
            "nav": {"kb": has_kb(request), "status": issues.is_public(),
                    "open": registration != "disabled" or not login_required},
            "registration": registration, "login_required": login_required,
            "allow_reset": switched_on("allow_pw_reset", "1"), "verify_email": switched_on("client_verify_email", "1"),
        })


def user_info(who) -> dict | None:
    if who is None:
        return None
    return {"id": who.user.pk, "name": display_name(who.user), "email": email_of(who.user), "guest": who.guest,
            "ticket_id": who.ticket_id, "must_change_password": who.must_change_password}


class Logo(PortalView):
    offline_ok = True

    def get(self, request):
        try:
            per_language = json.loads(core("lang_logos") or "{}") or {}
        except ValueError:
            per_language = {}
        wanted = {str(k).lower(): v for k, v in per_language.items()} if isinstance(per_language, dict) else {}
        url = wanted.get(language(request).replace("-", "_").lower())
        if url and url.startswith(("http://", "https://")):
            return HttpResponseRedirect(url)
        value = core("client_logo_id")
        file = File.objects.filter(pk=int(value), ft="L", type__in=files.INLINE_IMAGES).first() if value.isdigit() else None
        if file is None:
            return HttpResponseRedirect(f"{settings.OST_ROOT_PATH}assets/default/images/logo.png")
        response = HttpResponse(files.content(file), content_type=file.type)
        response["X-Content-Type-Options"] = "nosniff"
        return response


class Home(PortalView):
    def get(self, request):
        lang = language(request)
        value = core("landing_page_id")
        page = Content.objects.filter(pk=int(value)).first() if value.isdigit() else None
        featured = []
        if knowledge_base_open(request):
            for category in FaqCategory.objects.filter(ispublic=FEATURED).order_by("name"):
                top = Faq.objects.filter(category_id=category.pk).exclude(ispublished=0).order_by("-ispublished", "pk")[:5]
                featured.append({"name": category_text(category, lang)["name"], "articles": [
                    {"id": f.pk, "question": question(f, lang), "teaser": teaser(f.answer)} for f in top]})
        body = page_content(page, lang, f"{BASE}/pages/{slug(page.name)}")[1] if page else ""
        return Response({"image": core("landing_image_url"), "html": body, "featured": featured,
                         "sidebar": sidebar(request, lang)})


def teaser(answer: str) -> str:
    text = " ".join(html_to_text(answer or "").split())
    return text if len(text) <= 150 else text[:149] + "…"


def public_page(name_slug: str) -> Content:
    """A site page of type "other", or the landing page (for its pictures)."""
    value = core("landing_page_id")
    for page in Content.objects.filter(isactive=1, type__in=("other", "landing")).order_by("pk"):
        if (page.type == "other" or str(page.pk) == value) and slug(page.name) == name_slug:
            return page
    raise Problem(404, "not-found", "Page Not Found")


class Page(PortalView):
    def get(self, request, name_slug: str):
        page, lang = public_page(slug(name_slug)), language(request)
        name, body = page_content(page, lang, f"{BASE}/pages/{slug(page.name)}")
        return Response({"name": name, "html": body, "sidebar": sidebar(request, lang)})


class PageAttachment(PortalView):
    def get(self, request, name_slug: str, attachment_id: int):
        return kb_files.serve(PAGE_FILES, public_page(slug(name_slug)).pk, attachment_id)


# ---- the knowledge base --------------------------------------------------------------------------------------

def counts() -> dict[int, int]:
    return dict(published().values_list("category_id").annotate(n=Count("pk")))


def topic_choices(faqs) -> list[dict]:
    names = kb.topic_names()
    linked = set(FaqTopic.objects.filter(faq_id__in=faqs.values("pk")).values_list("topic_id", flat=True))
    return sorted(({"id": pk, "name": names[pk]} for pk in linked if pk in names), key=lambda t: t["name"].lower())


def filters(lang: str) -> dict:
    used = counts()
    categories = [{"id": c.pk, "name": category_text(c, lang)["name"]}
                  for c in FaqCategory.objects.filter(pk__in=used).order_by("name")]
    return {"topics": topic_choices(published()), "categories": categories}


class Overview(PortalView):
    def get(self, request):
        require_kb(request)
        lang, used = language(request), counts()
        visible = {c.pk: c for c in FaqCategory.objects.filter(ispublic__gt=0).order_by("name")}
        out = []
        for category in visible.values():
            if category.category_pid_id in visible:
                continue
            text = category_text(category, lang)
            subs = [{"id": c.pk, "name": category_text(c, lang)["name"], "count": used.get(c.pk, 0)}
                    for c in visible.values() if c.category_pid_id == category.pk]
            faqs = published().filter(category_id=category.pk).order_by("-ispublished", "question", "pk")[:5]
            out.append({"id": category.pk, "name": text["name"], "description": richtext.show(text["description"]),
                        "count": used.get(category.pk, 0) + sum(s["count"] for s in subs), "subs": subs,
                        "faqs": [{"id": f.pk, "question": question(f, lang)} for f in faqs]})
        return Response({"categories": out, "topics": topic_choices(published())})


class Category(PortalView):
    def get(self, request, category_id: int):
        require_kb(request)
        lang, used = language(request), counts()
        category = FaqCategory.objects.filter(pk=category_id, ispublic__gt=0).first()
        if category is None:
            raise Problem(404, "not-found", "Unknown or invalid FAQ category")
        children = list(FaqCategory.objects.filter(category_pid=category.pk).order_by("name"))
        faqs = published().filter(category_id=category.pk)
        with_files = set(Attachment.objects.filter(type=kb_files.FAQ, inline=0, object_id__in=faqs.values("pk"))
                         .values_list("object_id", flat=True))
        text = category_text(category, lang)
        return Response({
            "id": category.pk, "name": kb.full_names().get(category.pk, ""),
            "description": richtext.show(text["description"]),
            "subs": [{"id": c.pk, "name": category_text(c, lang)["name"], "count": used.get(c.pk, 0)}
                     for c in children if c.ispublic],
            "faqs": [{"id": f.pk, "question": question(f, lang), "files": f.pk in with_files}
                     for f in faqs.order_by("-ispublished", "question", "pk")],
            "has_children": bool(children), "topics": topic_choices(faqs),
        })


def number(request, name: str) -> int:
    value = request.query_params.get(name, "")
    return int(value) if value.isascii() and value.isdigit() else 0


class Search(PortalView):
    def get(self, request):
        require_kb(request)
        lang, q = language(request), request.query_params.get("q", "").strip()[:200]
        found = published()
        if category := number(request, "category"):
            found = found.filter(category_id=category)
        if topic := number(request, "topic"):
            found = found.filter(pk__in=FaqTopic.objects.filter(topic_id=topic).values("faq_id"))
        if q:
            found = found.filter(kb.search_q(q))
        rows = [{"id": f.pk, "question": question(f, lang)} for f in found.order_by("question", "pk")[:kb.SEARCH_LIMIT]]
        return Response({"faqs": rows, **filters(lang)})


def public_faq(faq_id: int) -> Faq:
    faq = published().filter(pk=faq_id).first()
    if faq is None:
        raise Problem(404, "not-found", "Unknown or invalid FAQ article")
    return faq


class Article(PortalView):
    def get(self, request, faq_id: int):
        require_kb(request)
        faq, lang = public_faq(faq_id), language(request)
        base = f"{BASE}/kb/faqs/{faq.pk}"
        text = kb_files.localized(kb_files.tag(FAQ_TEXT, faq.pk), lang, {"question": faq.question, "answer": faq.answer})
        names = kb.topic_names()
        linked = FaqTopic.objects.filter(faq_id=faq.pk).values_list("topic_id", flat=True)
        return Response({
            "id": faq.pk, "question": text["question"],
            "html": richtext.show(kb_files.viewable(text["answer"], kb_files.FAQ, faq.pk, base)), "updated": faq.updated,
            "category": {"id": faq.category_id, "name": kb.full_names().get(faq.category_id, "")},
            "files": [{"name": f["name"], "url": f["url"]} for f in kb_files.listed(kb_files.FAQ, faq.pk, base)],
            "topics": [names[t] for t in linked if t in names], **filters(lang),
        })


class ArticleAttachment(PortalView):
    def get(self, request, faq_id: int, attachment_id: int):
        require_kb(request)
        return kb_files.serve(kb_files.FAQ, public_faq(faq_id).pk, attachment_id)
