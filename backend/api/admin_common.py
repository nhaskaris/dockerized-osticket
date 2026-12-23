"""What the admin screens share (app-admin.php): administrators only, bulk results and small checks."""

from django.utils.html import strip_tags
from rest_framework import serializers
from rest_framework.views import APIView

from .directory import invalid
from .i18n.current import say, tr
from .problems import Problem


class AdminView(APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not request.user.staff.isadmin:
            raise Problem(403, "forbidden", "Access Denied")


class BulkInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=200)


def validated(cls, request) -> dict:
    data = cls(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


def each(ids: list[int], action) -> dict:
    """Run the action per id; `action` raises Problem for one that can't be done."""
    done, failed = [], []
    for pk in dict.fromkeys(ids):
        try:
            action(pk)
            done.append(pk)
        except Problem as exc:
            failed.append({"id": pk, "detail": tr(str(exc.detail))})
    return {"done": done, "failed": failed}


def clean_name(value, label: str, limit: int) -> str:
    name = strip_tags(value or "").strip()
    if not name:
        raise invalid("name", say('%s name is required', tr(label)))
    if len(name) > limit:
        raise invalid("name", "Name is too long")
    return name


def full_name(staff) -> str:
    return " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username
