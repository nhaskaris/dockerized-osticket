"""/kb and /canned-responses: kb, catlist, cat, catsave, catact, faq*, canned*."""

from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import FaqCategory

from . import canned, kb, kb_files, richtext
from .directory import require
from .exports import download, paper_of, safe_name
from .i18n import resolve
from .i18n.current import say
from .problems import Problem


def language(request) -> str:
    return resolve.for_request(request)


def number(request, name: str) -> int:
    value = request.query_params.get(name, "")
    if value and not value.isdigit():
        raise Problem(422, "invalid", say('%s must be a number', name))
    return int(value or 0)


def validated(cls, request, **kwargs) -> dict:
    data = cls(data=request.data, **kwargs)
    data.is_valid(raise_exception=True)
    return data.validated_data


class Overview(APIView):
    """?q=, ?topic=, ?category=: search, one category, or the home page."""

    def get(self, request):
        return Response(kb.overview(request.user.staff, lang=language(request), q=request.query_params.get("q", "").strip(),
                                    topic=number(request, "topic"), category=number(request, "category")))


class ManageView(APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require(request.user.staff, kb.MANAGE)


class CategoryInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=255)
    description = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    parent = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    visibility = serializers.IntegerField(required=False, min_value=0, max_value=2)
    translations = serializers.DictField(required=False)


def category_form(staff, pk: int | None) -> dict:
    names = kb.full_names()
    tops = [c for c in FaqCategory.objects.order_by("name") if not c.category_pid_id and c.pk != pk]
    out: dict = {"parents": [{"id": c.pk, "name": names[c.pk]} for c in tops], "languages": kb_files.languages(),
                 "values": None}
    if pk:
        c = kb.find_category(pk)
        out["values"] = {"id": c.pk, "name": c.name or "", "visibility": c.ispublic, "parent": c.category_pid_id or None,
                         "description": richtext.clean(c.description or ""), "notes": richtext.clean(c.notes or ""),
                         "translations": kb_files.translations(kb_files.tag(kb.CATEGORY_TEXT, c.pk))}
    return out


class Categories(ManageView):
    def get(self, request):
        ordering = request.query_params.get("ordering") or "name"
        key = ordering.lstrip("-")
        sorts = {"name": "full_name", "visibility": "public", "articles": "articles", "updated": "updated"}
        if key not in sorts:
            raise Problem(422, "invalid", say('ordering must be one of %s', ', '.join(sorts)))
        staff, names, counts = request.user.staff, kb.full_names(), kb.article_counts()
        rows = [kb.category_row(staff, c, counts, names, language(request)) for c in FaqCategory.objects.all()]
        rows.sort(key=lambda r: r[sorts[key]].lower() if isinstance(r[sorts[key]], str) else r[sorts[key]],
                  reverse=ordering.startswith("-"))
        return Response({"results": rows})

    def post(self, request):
        staff = request.user.staff
        category = kb.save_category(staff, None, validated(CategoryInput, request))
        return Response(category_form(staff, category.pk), status=status.HTTP_201_CREATED)


class CategoryForm(ManageView):
    def get(self, request):
        return Response(category_form(request.user.staff, None))


class CategoryDetail(ManageView):
    def get(self, request, category_id: int):
        return Response(category_form(request.user.staff, category_id))

    def patch(self, request, category_id: int):
        staff = request.user.staff
        kb.save_category(staff, kb.find_category(category_id), validated(CategoryInput, request))
        return Response(category_form(staff, category_id))

    def delete(self, request, category_id: int):
        kb.delete_category(kb.find_category(category_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class FaqInput(serializers.Serializer):
    question = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    answer = serializers.CharField(required=False, allow_blank=True, max_length=500_000)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    category = serializers.IntegerField(required=False, min_value=0)
    visibility = serializers.IntegerField(required=False, min_value=0, max_value=2)
    topics = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)
    new_files = serializers.ListField(required=False, child=serializers.CharField(max_length=120), max_length=20)
    keep_files = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)
    translations = serializers.DictField(required=False)


class Faqs(ManageView):
    def post(self, request):
        staff = request.user.staff
        faq = kb.save_faq(staff, None, validated(FaqInput, request))
        return Response(kb.faq_page(staff, faq.pk, language(request)), status=status.HTTP_201_CREATED)


class FaqForm(ManageView):
    def get(self, request):
        return Response(kb.faq_form(request.user.staff, number(request, "id") or None))


class FaqDetail(APIView):
    def get(self, request, faq_id: int):
        return Response(kb.faq_page(request.user.staff, faq_id, language(request)))

    def patch(self, request, faq_id: int):
        staff = request.user.staff
        require(staff, kb.MANAGE)
        kb.save_faq(staff, kb.find_faq(faq_id), validated(FaqInput, request))
        return Response(kb.faq_page(staff, faq_id, language(request)))

    def delete(self, request, faq_id: int):
        require(request.user.staff, kb.MANAGE)
        kb.delete_faq(kb.find_faq(faq_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class FaqPrint(APIView):
    def get(self, request, faq_id: int):
        staff = request.user.staff
        faq = kb.find_faq(faq_id)
        data = kb.faq_pdf(staff, faq, paper_of(request, staff), language(request))
        return download(f"{safe_name(faq.question)[:80]}.pdf", "application/pdf", data)


class FaqAttachment(APIView):
    def get(self, request, faq_id: int, attachment_id: int):
        return kb_files.serve(kb_files.FAQ, kb.find_faq(faq_id).pk, attachment_id)


class CannedView(APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        canned.require(request.user.staff)


class CannedInput(serializers.Serializer):
    title = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    response = serializers.CharField(required=False, allow_blank=True, max_length=200_000)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
    department = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    enabled = serializers.BooleanField(required=False)
    new_files = serializers.ListField(required=False, child=serializers.CharField(max_length=120), max_length=20)
    keep_files = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=200)


class CannedList(CannedView):
    def get(self, request):
        return Response({"results": canned.rows(request.user.staff, request.query_params.get("ordering") or "title")})

    def post(self, request):
        staff = request.user.staff
        data = validated(CannedInput, request)
        data.setdefault("department", None)
        saved = canned.save(staff, None, data)
        return Response(canned.form(staff, saved.pk), status=status.HTTP_201_CREATED)


class CannedForm(CannedView):
    def get(self, request):
        return Response(canned.form(request.user.staff, None))


class CannedDetail(CannedView):
    def get(self, request, canned_id: int):
        return Response(canned.form(request.user.staff, canned_id))

    def patch(self, request, canned_id: int):
        staff = request.user.staff
        canned.save(staff, canned.find(staff, canned_id), validated(CannedInput, request))
        return Response(canned.form(staff, canned_id))

    def delete(self, request, canned_id: int):
        canned.delete(canned.find(request.user.staff, canned_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class CannedBulkInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=200)
    action = serializers.ChoiceField(choices=("enable", "disable", "delete"))


class CannedBulk(CannedView):
    def post(self, request):
        staff = request.user.staff
        data = validated(CannedBulkInput, request)
        found = [canned.find(staff, pk) for pk in dict.fromkeys(data["ids"])]
        done, failed = [], []
        for item in found:
            pk = item.pk
            try:
                if data["action"] == "delete":
                    canned.delete(item)
                else:
                    canned.set_enabled(item, data["action"] == "enable")
                done.append(pk)
            except Problem as exc:
                failed.append({"id": pk, "detail": str(exc.detail)})
        return Response({"done": done, "failed": failed})


class CannedAttachment(CannedView):
    def get(self, request, canned_id: int, attachment_id: int):
        return kb_files.serve(kb_files.CANNED, canned.find(request.user.staff, canned_id).pk, attachment_id)
