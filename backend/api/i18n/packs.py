"""Turns an osTicket language pack (<code>.phar) into the files this backend reads:
<code>/LC_MESSAGES/django.po and <code>/email/<message>.yaml (the stock texts of the message templates)."""

import re
from pathlib import Path

from . import po
from .phar import phar_members, php_entries

CATALOGUE = "LC_MESSAGES/messages.mo.php"
EMAIL = re.compile(r"templates/email/([a-z]+(?:\.[a-z]+)+\.yaml)")
CODE = re.compile(r"[a-z]{2,3}(_[A-Z]{2,4})?")
DEFAULT_PLURALS = "nplurals=2; plural=(n != 1);"


def entries(catalogue: dict) -> tuple[str, dict]:
    """The plural rule of the header, and {(context, text, plural text or None): [forms]}."""
    header = catalogue.get("", "")
    rule = re.search(r"^Plural-Forms:[ \t]*(.+)$", header, re.M) if isinstance(header, str) else None
    found: dict = {}
    for key, value in catalogue.items():
        if isinstance(value, dict):  # a numeric text such as "0" that PHP turned into an integer key
            value = next((v for v in value.values() if isinstance(v, str)), "")
        context, _, text = str(key).rpartition("\x04")
        text, plural, *_ = [*text.split("\0"), None]
        if not text or not value.strip("\0"):
            continue
        # a text listed both alone and as a plural can be in a .po only once; the plural says more
        found.pop((context, text, None), None) if plural is not None else None
        if plural is None and any(k[:2] == (context, text) for k in found):
            continue
        found[context, text, plural] = value.split("\0")
    return (rule.group(1).strip() if rule else DEFAULT_PLURALS), found


def convert(pack: Path, out: Path) -> int:
    """Writes the files of one pack below `out`; returns how many texts its catalogue has."""
    code = pack.stem
    if not CODE.fullmatch(code):
        raise ValueError(f"{pack.name}: the file name must be a language code such as el or pt_BR")
    members = phar_members(pack.read_bytes(), lambda name: name == CATALOGUE or EMAIL.fullmatch(name) is not None)
    if not members:
        raise ValueError(f"{pack.name}: neither texts nor message templates in this file")
    count = 0
    if catalogue := members.pop(CATALOGUE, None):  # some regional packs carry no texts of their own
        rule, found = entries(php_entries(catalogue.decode("utf-8")))
        target = out / code / "LC_MESSAGES"
        target.mkdir(parents=True, exist_ok=True)
        (target / "django.po").write_text(po.write(code, rule, found), encoding="utf-8")
        count = len(found)
    for name, data in members.items():
        (out / code / "email").mkdir(parents=True, exist_ok=True)
        (out / code / "email" / EMAIL.fullmatch(name)[1]).write_bytes(data)
    return count
