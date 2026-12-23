"""/system-logs, /system and /assets for administrators: adminlog*, adminsystem*, adminasset*."""

from django.utils.dateparse import parse_date
from rest_framework import serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from osticket.models import Syslog

from . import admin_assets as assets
from . import admin_system as system
from . import richtext
from .admin_common import AdminView, BulkInput, validated
from .directory import invalid
from .i18n.current import tr
from .problems import Problem
from .views import Pagination


class LogBulk(BulkInput):
    action = serializers.ChoiceField(choices=("delete",))


def _day(request, name: str):
    value = request.query_params.get(name, "")
    if not value:
        return None
    try:
        day = parse_date(value)
    except ValueError:
        day = None
    if day is None:
        raise invalid(name, "Use the form YYYY-MM-DD")
    return day


class SystemLogs(AdminView):
    def get(self, request):
        staff, query = request.user.staff, request.query_params
        rows = system.logs(staff, query.get("type", ""), _day(request, "from"), _day(request, "to"),
                           query.get("ordering") or "-date")
        paginator = Pagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response([system.log_row(staff, r) for r in page])


class SystemLog(AdminView):
    def get(self, request, log_id: int):
        row = Syslog.objects.filter(pk=log_id).first()
        if row is None:
            raise Problem(404, "not-found", tr("Unknown or invalid log entry"))
        return Response({**system.log_row(request.user.staff, row), "text": richtext.clean(row.log.replace(",", ", "))})


class SystemLogsBulk(AdminView):
    def post(self, request):
        ids = list(dict.fromkeys(validated(LogBulk, request)["ids"]))
        found = list(Syslog.objects.filter(pk__in=ids).values_list("pk", flat=True))
        Syslog.objects.filter(pk__in=found).delete()
        return Response({"done": found, "failed": [{"id": i, "detail": "Unknown or invalid log entry"}
                                                   for i in ids if i not in found]})


class SystemStatus(AdminView):
    def get(self, request):
        return Response(system.status(request.user.staff))


class UpdateChecks(AdminView):
    def post(self, request):
        system.check_for_release()
        return Response(system.release(request.user.staff))


class Assets(AdminView):
    def initialize_request(self, request, *args, **kwargs):
        drf = super().initialize_request(request, *args, **kwargs)
        if request.method == "POST":
            drf.parsers = [MultiPartParser()]
        return drf

    def get(self, request):
        return Response({"results": assets.listed()})

    def post(self, request):
        uploads = request.FILES.getlist("files")
        if not uploads or len(uploads) > 20:
            raise invalid("files", "Send 1 to 20 images")
        done, failed = [], []
        for upload in uploads:
            try:
                done.append(assets.save(upload))
            except Problem as exc:
                if exc.status_code >= 500:
                    raise
                failed.append({"name": upload.name, "detail": str(exc.detail)})
        if not done:
            raise invalid("files", " ".join(f"{f['name']}: {f['detail']}" for f in failed))
        return Response({"done": done, "failed": failed}, status=status.HTTP_201_CREATED)


class Asset(AdminView):
    def delete(self, request, name: str):
        assets.delete(name)
        return Response(status=status.HTTP_204_NO_CONTENT)
