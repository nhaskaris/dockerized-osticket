"""Reads osTicket's language packs without PHP: a .phar is a PHP stub plus a file list, and the compiled catalogue in
it is a PHP array literal."""

import bz2
import re
import struct
import zlib

MARKER = b"__HALT_COMPILER(); ?>"
CATALOGUE = "LC_MESSAGES/messages.mo.php"
GZIP, BZIP2 = 0x1000, 0x2000


def phar_members(data: bytes, wanted=lambda name: True) -> dict[str, bytes]:
    """{name: content} of the files in a PHAR whose name `wanted` accepts."""
    start = data.find(MARKER)
    if start < 0:
        return {}
    pos = start + len(MARKER)
    if data[pos:pos + 2] == b"\r\n":
        pos += 2
    manifest_length, count = struct.unpack_from("<II", data, pos)
    cursor = pos + 14  # manifest length, file count, API version (2), global flags (4)
    cursor += 4 + struct.unpack_from("<I", data, cursor)[0]  # alias
    cursor += 4 + struct.unpack_from("<I", data, cursor)[0]  # metadata
    offset = pos + 4 + manifest_length
    found = {}
    for _ in range(count):
        (name_length,) = struct.unpack_from("<I", data, cursor)
        name = data[cursor + 4:cursor + 4 + name_length].decode("utf-8", "replace")
        cursor += 4 + name_length
        _size, _time, compressed, _crc, flags, meta = struct.unpack_from("<IIIIII", data, cursor)
        cursor += 24 + meta
        if wanted(name):
            blob = data[offset:offset + compressed]
            if flags & GZIP:
                blob = zlib.decompress(blob, -zlib.MAX_WBITS)
            elif flags & BZIP2:
                blob = bz2.decompress(blob)
            found[name] = blob
        offset += compressed
    return found


def phar_member(data: bytes, wanted: str) -> bytes | None:
    return phar_members(data, lambda name: name == wanted).get(wanted)


TOKEN = re.compile(r"""\s*(?:(?P<str>'(?:[^'\\]|\\.)*')|(?P<nul>"\\0")|(?P<arrow>=>)|(?P<array>array\s*\()|(?P<close>\))"""
                   r"""|(?P<comma>,)|(?P<dot>\.)|(?P<int>\d+)|(?P<semi>;)|(?P<ret><\?php\s+return))""", re.S)


def _unquote(raw: str) -> str:
    return raw[1:-1].replace("\\\\", "\x00").replace("\\'", "'").replace("\x00", "\\")


def php_entries(source: str) -> dict:
    """The catalogue (a PHP array literal) as it is: 'text' => 'translation'; a plural has its forms joined with NUL,
    and a text with a context is "context\\x04text"."""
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
    return array()


def php_array(source: str) -> dict[str, str]:
    """{text: translation}; of a plural the first form."""
    flat: dict[str, str] = {}
    for key, value in php_entries(source).items():
        if isinstance(value, dict):  # a numeric text such as "0" that PHP turned into an integer key
            value = next((v for v in value.values() if isinstance(v, str)), "")
        flat.setdefault(str(key).split("\0")[0], value.split("\0")[0])
    return flat
