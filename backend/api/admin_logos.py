"""The logos and login backdrops of the Company settings: upload, choose and delete (scp/app-settings.php)."""

import io

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from PIL import Image
from rest_framework import serializers
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from osticket.models import Config, File, FileChunk

from . import admin_settings, files
from .admin_common import AdminView, validated
from .directory import invalid
from .problems import Problem

KINDS = {"logo": "L", "backdrop": "B"}
# config key -> the kind of picture it takes
PLACES = {"client_logo_id": "L", "staff_logo_id": "L", "staff_dark_logo_id": "L", "staff_backdrop_id": "B"}
FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}
MAX_BYTES = 5 * 1024 * 1024


def chosen() -> dict[str, int]:
    found = dict(Config.objects.filter(namespace="core", key__in=PLACES).values_list("key", "value"))
    return {key: int(found[key]) if str(found.get(key) or "").isdigit() else 0 for key in PLACES}


def payload() -> dict:
    values = chosen()
    used = set(values.values())

    def listed(kind):
        return [{"id": f.pk, "name": f.name, "used": f.pk in used, "url": f"/api/v1/settings/logo/{f.pk}"}
                for f in File.objects.filter(ft=KINDS[kind]).order_by("created", "pk")]

    return {"logos": listed("logo"), "backdrops": listed("backdrop"), "values": values}


def picture(upload, kind: str) -> tuple[bytes, str]:
    if upload is None:
        raise invalid("file", "Select an image to upload")
    if upload.size > MAX_BYTES:
        raise invalid("file", "The image is too large")
    data = upload.read()
    try:
        image = Image.open(io.BytesIO(data))
        image.verify()
        width, height = image.size
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise invalid("file", "Invalid image file type") from None
    if image.format not in FORMATS:
        raise invalid("file", "Invalid image file type")
    if kind == "logo" and width < 2 * height:
        raise invalid("file", "Image is too square. Upload a wider image")
    return data, FORMATS[image.format]


def store(name: str, data: bytes, mime: str, ft: str) -> File:
    key, sig = files.key_and_signature(data)
    file = File.objects.create(ft=ft, bk="D", type=mime, size=len(data), key=key, signature=sig, name=name,
                               created=timezone.now())
    for index in range(0, len(data), files.CHUNK_SIZE):
        FileChunk.objects.create(file=file, chunk_id=index // files.CHUNK_SIZE, filedata=data[index:index + files.CHUNK_SIZE])
    return file


class ChoiceInput(serializers.Serializer):
    client_logo_id = serializers.IntegerField(required=False, min_value=0)
    staff_logo_id = serializers.IntegerField(required=False, min_value=0)
    staff_dark_logo_id = serializers.IntegerField(required=False, min_value=0)
    staff_backdrop_id = serializers.IntegerField(required=False, min_value=0)


class DeleteInput(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)


class Logos(AdminView):
    parser_classes = [JSONParser, MultiPartParser]

    def get(self, request):
        return Response(payload())

    @transaction.atomic
    def put(self, request):
        """A new picture (multipart `file`, `kind`)."""
        kind = "backdrop" if request.data.get("kind") == "backdrop" else "logo"
        upload = request.FILES.get("file")
        data, mime = picture(upload, kind)
        store(upload.name.replace("\\", "/").rsplit("/", 1)[-1][:255], data, mime, KINDS[kind])
        return Response(payload(), status=201)

    @transaction.atomic
    def patch(self, request):
        """Which picture each place uses; 0 is the built-in one."""
        data = validated(ChoiceInput, request)
        for key, pk in data.items():
            if pk and not File.objects.filter(pk=pk, ft=PLACES[key]).exists():
                raise invalid(key, "Select a value from the list")
        admin_settings.write({key: str(pk) if pk else "" for key, pk in data.items()})
        return Response(payload())

    @transaction.atomic
    def delete(self, request):
        pk = validated(DeleteInput, request)["id"]
        file = File.objects.filter(pk=pk, ft__in=KINDS.values()).first()
        if file is None:
            raise Problem(404, "not-found", "No such image")
        if pk in chosen().values():
            raise Problem(409, "in-use", "This image is in use")
        FileChunk.objects.filter(file=file).delete()
        file.delete()
        return Response(payload())


class LogoImage(AdminView):
    def get(self, request, pk: int):
        file = File.objects.filter(pk=pk, ft__in=KINDS.values(), type__in=FORMATS.values()).first()
        if file is None:
            raise Problem(404, "not-found", "No such image")
        response = HttpResponse(files.content(file), content_type=file.type)
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, max-age=3600"
        return response
