"""GET /translations: the texts of the screens in the user's language (the PHP's r=strings).

osTicket's language packs are PHAR archives (`<code>.phar`, a PHP stub plus a file list) holding the compiled catalogue
`LC_MESSAGES/messages.mo.php`, a PHP array of 'English text' => 'translation'. They are read here without PHP: the PHAR
manifest is parsed and the array literal decoded. Packs are looked for in OST_LANGUAGES_DIR. With OST_STRINGS_FILE (the
list of texts the React code uses, written at its build) only those texts are sent; without it the whole catalogue.
"""

import functools
import json
import re
from pathlib import Path

from django.conf import settings
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import StaffSessionAuthentication
from .i18n.phar import phar_member, php_array
from .i18n.resolve import for_request

CATALOGUE = "LC_MESSAGES/messages.mo.php"


@functools.lru_cache(maxsize=8)
def _catalogue(path: str, modified: float) -> dict[str, str]:
    member = phar_member(Path(path).read_bytes(), CATALOGUE)
    pairs = php_array(member.decode("utf-8")) if member else {}
    pairs.pop("", None)  # the header entry
    return {k: v for k, v in pairs.items() if v and v != k}


def pack_for(code: str) -> Path | None:
    """The language pack for a locale such as el, pt_BR or pt-br (the exact one, else the language alone)."""
    folder = Path(settings.OST_LANGUAGES_DIR)
    code = code.replace("-", "_")
    head, _, tail = code.partition("_")
    for name in dict.fromkeys([code, f"{head.lower()}_{tail.upper()}" if tail else head.lower(), head.lower()]):
        if re.fullmatch(r"[A-Za-z]{2,3}(_[A-Za-z0-9]{2,4})?", name) and (path := folder / f"{name}.phar").is_file():
            return path
    return None


@functools.lru_cache(maxsize=1)
def _wanted(path: str, modified: float) -> frozenset[str]:
    try:
        return frozenset(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return frozenset()


def translator(request):
    """t(text) for what the server itself writes out, such as a CSV."""
    pack = pack_for(for_request(request))
    words = _catalogue(str(pack), pack.stat().st_mtime) if pack else {}
    return lambda text: words.get(text, text)


class Translations(APIView):
    """The same answer signed in or not (the sign-in screens need it too)."""

    authentication_classes = [StaffSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        language = for_request(request)
        pack = None if language.lower().startswith("en") else pack_for(language)
        strings: dict[str, str] = {}
        if pack is not None:
            strings = _catalogue(str(pack), pack.stat().st_mtime)
            strings_file = Path(settings.OST_STRINGS_FILE) if settings.OST_STRINGS_FILE else None
            if strings_file and strings_file.is_file():
                keys = _wanted(str(strings_file), strings_file.stat().st_mtime)
                strings = {k: v for k, v in strings.items() if k in keys}
        response = Response({"language": language if pack is not None or language.lower().startswith("en") else "en_US",
                             "strings": strings})
        response["Vary"] = "Accept-Language, Cookie"
        response["Cache-Control"] = "private, max-age=300"
        return response
