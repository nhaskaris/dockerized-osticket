"""GET /translations: the texts of the screens in the language of the request, from the .po files (api/i18n/catalog.py).
With OST_STRINGS_FILE (the list of texts the React code uses, written at its build) only those are sent; without it
every text of the language."""

import functools
import json
from pathlib import Path

from django.conf import settings
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import StaffSessionAuthentication
from .i18n import catalog, formats
from .i18n.resolve import for_request
from .languages import is_rtl


@functools.lru_cache(maxsize=1)
def _wanted(path: str, modified: float) -> frozenset[str]:
    try:
        return frozenset(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return frozenset()


def _words(language: str) -> tuple[bool, dict[str, str]]:
    """Whether the texts are in that language (English is what the code holds), and the translations."""
    if language.lower().startswith("en"):
        return True, {}
    found = catalog.find(language)
    return found is not None, catalog.words(found) if found else {}


def translator(request):
    """t(text) for what the server itself writes out, such as a CSV."""
    words = _words(for_request(request))[1]
    return lambda text: words.get(text, text)


class Translations(APIView):
    """The same answer signed in or not (the sign-in screens need it too)."""

    authentication_classes = [StaffSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        language = for_request(request)
        known, strings = _words(language)
        strings_file = Path(settings.OST_STRINGS_FILE) if settings.OST_STRINGS_FILE else None
        if strings and strings_file and strings_file.is_file():
            keys = _wanted(str(strings_file), strings_file.stat().st_mtime)
            strings = {k: v for k, v in strings.items() if k in keys}
        found = catalog.find(language) if known and not language.lower().startswith("en") else None
        response = Response({"language": language if known else "en_US", "strings": strings,
                             "plurals": catalog.plurals(found) if found else {}, "locale": formats.tag(request),
                             "rtl": known and is_rtl(language)})
        response["Vary"] = "Accept-Language, Cookie"
        response["Cache-Control"] = "private, max-age=300"
        return response
