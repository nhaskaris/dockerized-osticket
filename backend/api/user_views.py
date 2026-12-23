"""/users: the user directory (userlist, user, useradd, userset, useraccount, useract, userorg, usernote, userimport)."""

import csv
from datetime import UTC, datetime

from django.http import HttpResponse
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import FormEntry, FormEntryValue, Organization

from . import content_i18n, directory, users
from .create import USER_FORM_ID
from .directory import require
from .exports import delimiter, safe_cell
from .i18n import N_
from .i18n.current import tr
from .problems import Problem
from .views import Pagination

MAX_EXPORT = 20000
MAX_UPLOAD = 1024 * 1024


class UserView(APIView):
    """Every route here needs access to the user directory."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require(request.user.staff, users.DIRECTORY)


class UserInput(serializers.Serializer):
    name = serializers.CharField(max_length=128)
    email = serializers.CharField(max_length=255)
    values = serializers.DictField(required=False, default=dict)


class UserList(UserView):
    def get(self, request):
        staff = request.user.staff
        paginator = Pagination()
        page = paginator.paginate_queryset(users.listed(request.query_params), request, view=self)
        response = paginator.get_paginated_response(users.rows(staff, page))
        response.data["can"] = users.can(staff)
        return response

    def post(self, request):
        staff = request.user.staff
        require(staff, users.CREATE)
        data = UserInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = users.add(data.validated_data["name"], data.validated_data["email"], data.validated_data["values"])
        return Response(users.payload(staff, user.pk), status=status.HTTP_201_CREATED)


class UserForm(UserView):
    """The custom fields of the new-user form (name and e-mail are asked for separately)."""

    def get(self, request):
        fields = [directory.blank_info(f) for f in directory.form_fields(USER_FORM_ID) if directory.editable(f)
                  and f.name not in ("name", "email")]
        return Response({"fields": fields})


class UserExport(UserView):
    def get(self, request):
        staff = request.user.staff
        found = list(users.listed(request.query_params)[:MAX_EXPORT])
        extra = [f for f in directory.form_fields(USER_FORM_ID) if f.name not in ("name", "email")
                 and f.type not in ("thread", "file")]
        entries = dict(FormEntry.objects.filter(object_type="U", form_id=USER_FORM_ID).values_list("pk", "object_id"))
        answers = {(entries[v.entry_id], v.field_id): v.value
                   for v in FormEntryValue.objects.filter(entry_id__in=list(entries), field__in=extra)}
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="Users-{datetime.now(UTC):%Y%m%d}.csv"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        response.write("﻿")
        writer = csv.writer(response, delimiter=delimiter(request))
        writer.writerow([safe_cell(c) for c in [tr("Name"), tr(N_("Organization")), tr("Email"), *[content_i18n.phrase("field.label", f.pk, f.label) for f in extra]]])
        for row, user in zip(users.rows(staff, found), found, strict=True):
            cells = [row["name"], row["organization"], row["email"], *[answers.get((user.pk, f.pk)) or "" for f in extra]]
            writer.writerow([safe_cell(c) for c in cells])
        return response


class ImportInput(serializers.Serializer):
    text = serializers.CharField(required=False, allow_blank=True, default="", max_length=MAX_UPLOAD)
    file = serializers.FileField(required=False)


class UserImport(UserView):
    def post(self, request):
        data = ImportInput(data=request.data)
        data.is_valid(raise_exception=True)
        text = data.validated_data["text"]
        if upload := data.validated_data.get("file"):
            if upload.size > MAX_UPLOAD:
                raise Problem(422, "invalid", "The file is too large")
            try:
                text = upload.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                raise Problem(422, "invalid", "The file must be a UTF-8 CSV file") from None
        elif text.strip():
            text = f"name, email\n{text}"
        else:
            raise Problem(422, "invalid", "Paste a list of users or choose a CSV file")
        return Response({"imported": users.import_text(request.user.staff, text)})


class DirectoryImportInput(serializers.Serializer):
    email = serializers.EmailField(max_length=255)


class UserDirectory(UserView):
    """Search the LDAP directory and import a user from it."""

    def get(self, request):
        require(request.user.staff, users.CREATE)
        return Response(users.from_directory(request.query_params.get("q", "").strip()[:100]))

    def post(self, request):
        staff = request.user.staff
        require(staff, users.CREATE)
        data = DirectoryImportInput(data=request.data)
        data.is_valid(raise_exception=True)
        user = users.import_from_directory(data.validated_data["email"])
        return Response({"id": user.pk}, status=status.HTTP_201_CREATED)


class ChangeInput(serializers.Serializer):
    values = serializers.DictField(allow_empty=False)


class DeleteInput(serializers.Serializer):
    delete_tickets = serializers.BooleanField(required=False, default=False)


class UserDetail(UserView):
    def get(self, request, user_id: int):
        return Response(users.payload(request.user.staff, user_id))

    def patch(self, request, user_id: int):
        staff = request.user.staff
        require(staff, users.EDIT)
        data = ChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        users.update(users.find(user_id), data.validated_data["values"])
        return Response(users.payload(staff, user_id))

    def delete(self, request, user_id: int):
        data = DeleteInput(data=request.data)
        data.is_valid(raise_exception=True)
        users.delete(users.find(user_id), request.user.staff, delete_tickets=data.validated_data["delete_tickets"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class AccountInput(serializers.Serializer):
    username = serializers.CharField(required=False, allow_blank=True, max_length=64)
    password = serializers.CharField(required=False, allow_blank=True, max_length=128, trim_whitespace=False)
    locked = serializers.BooleanField(required=False)
    password_reset = serializers.BooleanField(required=False)
    password_change_forbidden = serializers.BooleanField(required=False)


class LockInput(serializers.Serializer):
    locked = serializers.BooleanField()


class UserAccountView(UserView):
    """POST registers the user, PUT edits the account, PATCH locks or unlocks it."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require(request.user.staff, users.MANAGE)

    def post(self, request, user_id: int):
        users.register(users.find(user_id))
        return Response(users.payload(request.user.staff, user_id), status=status.HTTP_201_CREATED)

    def put(self, request, user_id: int):
        data = AccountInput(data=request.data)
        data.is_valid(raise_exception=True)
        users.update_account(users.find(user_id), data.validated_data)
        return Response(users.payload(request.user.staff, user_id))

    def patch(self, request, user_id: int):
        data = LockInput(data=request.data)
        data.is_valid(raise_exception=True)
        users.set_locked(users.find(user_id), data.validated_data["locked"])
        return Response(users.payload(request.user.staff, user_id))


class UserPasswordReset(UserView):
    def post(self, request, user_id: int):
        users.send_reset(users.find(user_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserActivation(UserView):
    def post(self, request, user_id: int):
        users.send_activation(users.find(user_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrganizationInput(serializers.Serializer):
    organization = serializers.IntegerField(min_value=1, allow_null=True)


class UserOrganization(UserView):
    def put(self, request, user_id: int):
        require(request.user.staff, users.EDIT)
        data = OrganizationInput(data=request.data)
        data.is_valid(raise_exception=True)
        org = None
        if pk := data.validated_data["organization"]:
            org = Organization.objects.filter(pk=pk).first()
            if org is None:
                raise Problem(422, "invalid", "Select an organization")
        users.set_organization(users.find(user_id), org)
        return Response(users.payload(request.user.staff, user_id))


class NoteInput(serializers.Serializer):
    note = serializers.CharField(max_length=65535)


class UserNotes(UserView):
    def post(self, request, user_id: int):
        staff = request.user.staff
        require(staff, users.EDIT)
        data = NoteInput(data=request.data)
        data.is_valid(raise_exception=True)
        directory.add_note(staff, f"U{users.find(user_id).pk}", data.validated_data["note"])
        return Response(users.payload(staff, user_id), status=status.HTTP_201_CREATED)
