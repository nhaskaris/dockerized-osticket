"""Adding, removing and ordering the forms of a ticket, user or organization (manageForms / updateForms)."""

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Form, FormEntry, FormEntryValue, FormField

from . import actions, field_files, organizations, tasks, users
from . import permissions as perm
from .directory import invalid, require
from .fields import AGENT_VIEW
from .permissions import ticket_permissions
from .problems import Problem
from .ticket_views import visible_ticket

CUSTOM = "G"


def _record(staff, kind: str, object_id: int) -> str:
    """The object_type of the record, after the permission to change it was checked."""
    if kind == "tickets":
        ticket = visible_ticket(staff, object_id)
        actions.require(ticket_permissions(staff, ticket), perm.EDIT)
        return "T"
    module, letter = (users, "U") if kind == "users" else (organizations, "O")
    require(staff, module.EDIT)
    module.find(object_id)
    return letter


def _attached(letter: str, object_id: int) -> list[FormEntry]:
    return list(FormEntry.objects.filter(object_type=letter, object_id=object_id).select_related("form").order_by("sort", "pk"))


def payload(letter: str, object_id: int) -> dict:
    attached = _attached(letter, object_id)
    have = {e.form_id for e in attached}
    return {
        "forms": [{"id": e.form_id, "title": e.form.title, "removable": e.form.type == CUSTOM} for e in attached],
        "available": [{"id": f.pk, "title": f.title} for f in Form.objects.filter(type=CUSTOM).order_by("title")
                      if f.pk not in have],
    }


@transaction.atomic
def change(letter: str, object_id: int, wanted: list[int]) -> None:
    attached = _attached(letter, object_id)
    have = {e.form_id: e for e in attached}
    if any(e.form.type != CUSTOM and e.form_id not in wanted for e in attached):
        raise invalid("forms", "This form cannot be removed")
    custom = set(Form.objects.filter(type=CUSTOM).values_list("pk", flat=True))
    now = timezone.now()
    for sort, form_id in enumerate(dict.fromkeys(wanted), start=1):
        if entry := have.get(form_id):
            FormEntry.objects.filter(pk=entry.pk).update(sort=sort)
        elif form_id in custom:
            FormEntry.objects.create(form_id=form_id, object_id=object_id, object_type=letter, sort=sort,
                                     created=now, updated=now)
        else:
            raise invalid("forms", "Unknown form")
    gone = [e.pk for e in attached if e.form_id not in wanted]
    field_files.delete(e for e in attached if e.pk in gone)
    FormEntryValue.objects.filter(entry_id__in=gone).delete()
    FormEntry.objects.filter(pk__in=gone).delete()


class RecordFieldFile(APIView):
    def get(self, request, kind: str, object_id: int, field_id: int, file_id: int):
        staff = request.user.staff
        object_id, field_id, file_id = int(object_id), int(field_id), int(file_id)
        if kind == "tasks":
            tasks.find(staff, object_id)
            letter = tasks.OBJECT
        else:
            module, letter = (users, "U") if kind == "users" else (organizations, "O")
            require(staff, users.DIRECTORY)
            module.find(object_id)
        for entry in _attached(letter, object_id):
            field = FormField.objects.filter(pk=field_id, form=entry.form_id, type="files").first()
            if field and (field.flags or 0) & AGENT_VIEW:
                return field_files.download(entry, field, file_id)
        raise Problem(404, "not-found", "No such attachment")


class FormsInput(serializers.Serializer):
    forms = serializers.ListField(child=serializers.IntegerField(min_value=1), max_length=50)


class RecordForms(APIView):
    def get(self, request, kind: str, object_id: int):
        object_id = int(object_id)
        return Response(payload(_record(request.user.staff, kind, object_id), object_id))

    def put(self, request, kind: str, object_id: int):
        object_id = int(object_id)
        data = FormsInput(data=request.data)
        data.is_valid(raise_exception=True)
        letter = _record(request.user.staff, kind, object_id)
        change(letter, object_id, data.validated_data["forms"])
        return Response(payload(letter, object_id))
