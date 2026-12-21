"""Names of languages for the language pickers (Internationalization::getLanguageDescription() without the intl extension):
"Ελληνικά (Greek)", "Português - BR (Portuguese)". The list is osTicket's include/i18n/langs.php, copied to langs.json."""

import functools
import json
from pathlib import Path


@functools.cache
def _langs() -> dict[str, dict]:
    return json.loads((Path(__file__).parent / "langs.json").read_text(encoding="utf-8"))


def describe(code: str) -> str:
    base, _, region = code.replace("-", "_").partition("_")
    info = _langs().get(base.lower())
    if info is None:
        return code
    native = f"{info['native']} - {region.upper()}" if region else info["native"]
    return f"{native} ({info['name']})"


def is_rtl(code: str) -> bool:
    return bool(_langs().get(code.replace("-", "_").partition("_")[0].lower(), {}).get("rtl"))
