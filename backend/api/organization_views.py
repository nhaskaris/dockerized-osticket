"""/organizations: orgs, orglist, org, orgnew, orgadd, orgset, orgact, orgusers, orgnote."""

from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Organization

from . import directory, organizations, users
from .directory import require
from .user_views import NoteInput
from .views import Pagination


class OrganizationLookup(APIView):
    """Organisations by name, for the "add to organization" choice."""

    def get(self, request):
        require(request.user.staff, users.DIRECTORY)
        qs = Organization.objects.order_by("name")
        if text := request.query_params.get("q", "").strip():
            qs = qs.filter(name__icontains=text)
        return Response({"results": [{"id": o.pk, "name": o.name} for o in qs[:50]]})


class OrganizationView(APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require(request.user.staff, users.DIRECTORY)


class OrganizationInput(serializers.Serializer):
    values = serializers.DictField(required=False)
    domain = serializers.CharField(required=False, allow_blank=True, max_length=256)
    manager = serializers.CharField(required=False, allow_blank=True, max_length=16)
    collaborate_all = serializers.BooleanField(required=False)
    collaborate_primary = serializers.BooleanField(required=False)
    assign_manager = serializers.BooleanField(required=False)
    sharing = serializers.ChoiceField(required=False, choices=list(organizations.SHARING), allow_blank=True)
    primary_contacts = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=1000)


class OrganizationList(OrganizationView):
    def get(self, request):
        staff = request.user.staff
        found, counts = organizations.listed(request.query_params)
        paginator = Pagination()
        page = paginator.paginate_queryset(found, request, view=self)
        response = paginator.get_paginated_response(
            [organizations.row(staff, o, counts.get(o.pk, 0)) for o in page])
        response.data["can"] = organizations.can(staff)
        return response

    def post(self, request):
        staff = request.user.staff
        require(staff, organizations.CREATE)
        data = OrganizationInput(data=request.data)
        data.is_valid(raise_exception=True)
        org = organizations.add(data.validated_data.get("values") or {})
        return Response(organizations.payload(staff, org.pk), status=status.HTTP_201_CREATED)


class OrganizationForm(OrganizationView):
    def get(self, request):
        fields = []
        for field in directory.form_fields(organizations.form_id()):
            if directory.editable(field):
                fields.append({**directory.blank_info(field), "name": field.name})
        return Response({"fields": fields})


class OrganizationDetail(OrganizationView):
    def get(self, request, org_id: int):
        return Response(organizations.payload(request.user.staff, org_id))

    def patch(self, request, org_id: int):
        staff = request.user.staff
        require(staff, organizations.EDIT)
        data = OrganizationInput(data=request.data)
        data.is_valid(raise_exception=True)
        organizations.update(organizations.find(org_id), data.validated_data)
        return Response(organizations.payload(staff, org_id))

    def delete(self, request, org_id: int):
        require(request.user.staff, organizations.DELETE)
        organizations.delete(organizations.find(org_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class MemberInput(serializers.Serializer):
    user = serializers.IntegerField(min_value=1)


class OrganizationUsers(OrganizationView):
    def post(self, request, org_id: int):
        staff = request.user.staff
        require(staff, users.EDIT)
        data = MemberInput(data=request.data)
        data.is_valid(raise_exception=True)
        organizations.add_member(organizations.find(org_id), data.validated_data["user"])
        return Response(organizations.payload(staff, org_id), status=status.HTTP_201_CREATED)


class OrganizationUser(OrganizationView):
    def delete(self, request, org_id: int, user_id: int):
        require(request.user.staff, users.EDIT)
        organizations.remove_member(organizations.find(org_id), user_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrganizationNotes(OrganizationView):
    def post(self, request, org_id: int):
        staff = request.user.staff
        require(staff, organizations.EDIT)
        data = NoteInput(data=request.data)
        data.is_valid(raise_exception=True)
        directory.add_note(staff, f"O{organizations.find(org_id).pk}", data.validated_data["note"])
        return Response(organizations.payload(staff, org_id), status=status.HTTP_201_CREATED)
