"""GET /translations: the texts of the screens in the user's language (the PHP's r=strings).

osTicket's language packs are PHAR archives (`<code>.phar`, a PHP stub plus a file list) holding the compiled catalogue
`LC_MESSAGES/messages.mo.php`, a PHP array of 'English text' => 'translation'. They are read here without PHP: the PHAR
manifest is parsed and the array literal decoded. Packs are looked for in OST_LANGUAGES_DIR. With OST_STRINGS_FILE (the
list of texts the React code uses, written at its build) only those texts are sent; without it the whole catalogue.
"""

import functools
import json
import re
import struct
import zlib
from pathlib import Path

from django.conf import settings
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Config

from .auth import StaffSessionAuthentication

MARKER = b"__HALT_COMPILER(); ?>"
CATALOGUE = "LC_MESSAGES/messages.mo.php"
GZIP, BZIP2 = 0x1000, 0x2000


def phar_member(data: bytes, wanted: str) -> bytes | None:
    start = data.find(MARKER)
    if start < 0:
        return None
    pos = start + len(MARKER)
    if data[pos:pos + 2] == b"\r\n":
        pos += 2
    manifest_length, count = struct.unpack_from("<II", data, pos)
    cursor = pos + 14  # manifest length, file count, API version (2), global flags (4)
    cursor += 4 + struct.unpack_from("<I", data, cursor)[0]  # alias
    cursor += 4 + struct.unpack_from("<I", data, cursor)[0]  # metadata
    offset = pos + 4 + manifest_length
    for _ in range(count):
        (name_length,) = struct.unpack_from("<I", data, cursor)
        name = data[cursor + 4:cursor + 4 + name_length].decode("utf-8", "replace")
        cursor += 4 + name_length
        _size, _time, compressed, _crc, flags, meta = struct.unpack_from("<IIIIII", data, cursor)
        cursor += 24 + meta
        if name == wanted:
            blob = data[offset:offset + compressed]
            if flags & GZIP:
                return zlib.decompress(blob, -zlib.MAX_WBITS)
            if flags & BZIP2:
                import bz2
                return bz2.decompress(blob)
            return blob
        offset += compressed
    return None


TOKEN = re.compile(r"""\s*(?:(?P<str>'(?:[^'\\]|\\.)*')|(?P<nul>"\\0")|(?P<arrow>=>)|(?P<array>array\s*\()|(?P<close>\))"""
                   r"""|(?P<comma>,)|(?P<dot>\.)|(?P<int>\d+)|(?P<semi>;)|(?P<ret><\?php\s+return))""", re.S)


def _unquote(raw: str) -> str:
    return raw[1:-1].replace("\\\\", "\x00").replace("\\'", "'").replace("\x00", "\\")


def php_array(source: str) -> dict[str, str]:
    """The catalogue (a PHP array literal): 'text' => 'translation', and for plurals 'one' . "\\0" . 'many' => array(0 => ..,
    1 => ..), which is read as 'one' => first form."""
    tokens = [(m.lastgroup, m.group(m.lastgroup)) for m in TOKEN.finditer(source)]
    pos = 0

    def text():
        nonlocal pos
        parts = [_unquote(tokens[pos][1])]
        pos += 1
        while pos + 1 < len(tokens) and tokens[pos][0] == "dot":
            piece = tokens[pos + 1]
            parts.append("\0" if piece[0] == "nul" else _unquote(piece[1]))
            pos += 2
        return "".join(parts)

    def array() -> dict:
        nonlocal pos
        out: dict = {}
        while pos < len(tokens) and tokens[pos][0] != "close":
            if tokens[pos][0] == "comma":
                pos += 1
                continue
            key = text() if tokens[pos][0] == "str" else int(tokens[pos][1])
            pos += 1 if not isinstance(key, str) else 0
            if tokens[pos][0] != "arrow":
                raise ValueError("unreadable catalogue")
            pos += 1
            if tokens[pos][0] == "array":
                pos += 1
                out[key] = array()
                pos += 1  # the closing bracket
            else:
                out[key] = text()
        return out

    while pos < len(tokens) and tokens[pos][0] != "array":
        pos += 1
    pos += 1
    flat: dict[str, str] = {}
    for key, value in array().items():
        if isinstance(value, dict):  # a numeric text such as "0" that PHP turned into an integer key
            value = next((v for v in value.values() if isinstance(v, str)), "")
        flat.setdefault(str(key).split("\0")[0], value.split("\0")[0])
    return flat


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


def choose_language(request, staff) -> str:
    """?lang=, else the agent's own language, else the browser's, else the help desk's default."""
    asked = request.query_params.get("lang", "")
    if asked and re.fullmatch(r"[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,4})?", asked):
        return asked
    if staff is not None and staff.lang:
        return staff.lang
    for part in request.META.get("HTTP_ACCEPT_LANGUAGE", "").split(","):
        tag = part.split(";")[0].strip()
        if tag and tag != "*" and (tag.lower().startswith("en") or pack_for(tag)):
            return tag
    default = Config.objects.filter(namespace="core", key="system_language").values_list("value", flat=True).first()
    return default or "en_US"


@functools.lru_cache(maxsize=1)
def _wanted(path: str, modified: float) -> frozenset[str]:
    try:
        return frozenset(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return frozenset()


def translator(request, staff):
    """t(text) for what the server itself writes out, such as a CSV."""
    pack = pack_for(choose_language(request, staff))
    words = _catalogue(str(pack), pack.stat().st_mtime) if pack else {}
    return lambda text: words.get(text, text)


class Translations(APIView):
    """The same answer signed in or not (the sign-in screens need it too)."""

    authentication_classes = [StaffSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        staff = request.user.staff if request.user.is_authenticated else None
        language = choose_language(request, staff)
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
