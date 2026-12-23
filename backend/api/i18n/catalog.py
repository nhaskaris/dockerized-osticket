"""The installed languages: <code>/LC_MESSAGES/django.po (texts) and <code>/email/ (stock message texts), in
backend/locale and, for a site's own additions and changes, in OST_EXTRA_LOCALE_DIR, which wins."""

import functools
import logging
import re
from pathlib import Path

from django.conf import settings

from . import po

log = logging.getLogger("api.i18n")
TEXTS = "LC_MESSAGES/django.po"
CODE = re.compile(r"[A-Za-z]{2,3}(_[A-Za-z0-9]{2,4})?")


def _folders() -> list[Path]:
    """The built-in folder first, so that the site's one overrides it."""
    return [Path(d) for d in (settings.OST_LOCALE_DIR, settings.OST_EXTRA_LOCALE_DIR) if d and Path(d).is_dir()]


def installed() -> list[str]:
    found = {p.name for folder in _folders() for p in folder.iterdir()
             if CODE.fullmatch(p.name) and ((p / TEXTS).is_file() or (p / "email").is_dir())}
    return sorted(found)


def find(code: str) -> str | None:
    """The installed language for a locale such as el, pt_BR or pt-br: the exact one, else the language alone."""
    head, _, tail = code.replace("-", "_").partition("_")
    have = set(installed())
    wanted = (code.replace("-", "_"), f"{head.lower()}_{tail.upper()}" if tail else head.lower(), head.lower())
    return next((name for name in wanted if name in have), None)


def file(code: str, relative: str) -> Path | None:
    """A file of an installed language, the site's own first."""
    return next((path for folder in reversed(_folders()) if (path := folder / code / relative).is_file()), None)


@functools.lru_cache(maxsize=32)
def _read(path: str, modified: float) -> dict[str, str]:
    try:
        return po.read(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("could not read %s", path)
        return {}


def header(code: str, name: str) -> str:
    path = file(code, TEXTS)
    text = _read(str(path), path.stat().st_mtime).get("", "") if path else ""
    found = re.search(rf"^{re.escape(name)}:[ \t]*(.+)$", text, re.M)
    return found[1].strip() if found else ""


def plurals(code: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for folder in _folders():
        if (path := folder / code / TEXTS).is_file():
            out |= po.plurals(path.read_text(encoding="utf-8"))
    return out


def words(code: str) -> dict[str, str]:
    """{English text: translation} of an installed language."""
    out: dict[str, str] = {}
    for folder in _folders():
        if (path := folder / code / TEXTS).is_file():
            out |= _read(str(path), path.stat().st_mtime)
    out.pop("", None)
    return {k: v for k, v in out.items() if v != k}
