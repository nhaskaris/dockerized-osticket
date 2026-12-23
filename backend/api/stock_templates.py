"""The message texts osTicket ships, used for any message a template set has not saved (EmailTemplate::fromInitialData):
the set's language pack first, then the English files."""

import re
from pathlib import Path

from django.conf import settings

from .i18n.phar import phar_member
from .translations import pack_for

BLOCK = re.compile(r"^(\w+):[ \t]*\|[ \t]*\n((?:(?:[ \t]+[^\n]*)?\n)*)", re.M)


def _blocks(source: str) -> dict[str, str]:
    """The `key: |` block texts of one of osTicket's YAML files (they use nothing else)."""
    out = {}
    for key, block in BLOCK.findall(source.replace("\r\n", "\n") + "\n"):
        lines = block.split("\n")
        indent = min((len(line) - len(line.lstrip()) for line in lines if line.strip()), default=0)
        out[key] = "\n".join(line[indent:] for line in lines).strip()
    return out


def _source(lang: str, code: str) -> str | None:
    member = f"templates/email/{code}.yaml"
    if lang and not lang.startswith("en") and (pack := pack_for(lang)) and (data := phar_member(pack.read_bytes(), member)):
        return data.decode("utf-8", "replace")
    path = Path(settings.OST_STOCK_DIR) / "email" / f"{code}.yaml"
    return path.read_text(encoding="utf-8") if path.is_file() else None


def stock(lang: str, code: str) -> tuple[str, str] | None:
    if not re.fullmatch(r"[a-z]+(\.[a-z]+)+", code) or (source := _source(lang, code)) is None:
        return None
    texts = _blocks(source)
    return (texts["subject"], texts["body"]) if texts.get("subject") and texts.get("body") else None
