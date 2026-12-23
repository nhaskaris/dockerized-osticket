#!/usr/bin/env python3
"""
Translations of the texts written in the code (standard library only).

  dev/i18n.py check          texts without Greek, or with other %s placeholders than the English (the pre-push check)
  dev/i18n.py update [lang]  add the missing texts, empty, to the language's .po file (default: el)
  dev/i18n.py status         how much of each language is translated
  dev/i18n.py list           every text and the files it is in (JSON)

Collected: t('...') in frontend/src, and t("...") and N_("...") in backend/api (N_ marks a text that is translated
later, from a table for instance). The translations are in backend/locale/<code>/LC_MESSAGES/django.po.
"""
import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCALE = ROOT / "backend" / "locale"
REQUIRED = ("el",)
QUOTED = re.compile(r"\bt\(\s*('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")")

spec = importlib.util.spec_from_file_location("po", ROOT / "backend" / "api" / "i18n" / "po.py")
po = importlib.util.module_from_spec(spec)
spec.loader.exec_module(po)


def found() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}

    def add(text: str, path: Path) -> None:
        out.setdefault(text, set()).add(str(path.relative_to(ROOT)))

    for path in sorted((ROOT / "frontend" / "src").glob("*.ts*")):
        if path.name != "i18n.ts":
            for match in QUOTED.finditer(path.read_text(encoding="utf-8")):
                add(re.sub(r"\\(['\"\\])", r"\1", match[1][1:-1]), path)
    for path in sorted((ROOT / "backend" / "api").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("t", "N_")
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                add(node.args[0].value, path)
    return out


def po_file(language: str) -> Path:
    return LOCALE / language / "LC_MESSAGES" / "django.po"


def translations(language: str) -> dict[str, str]:
    path = po_file(language)
    return po.read(path.read_text(encoding="utf-8")) if path.is_file() else {}


def placeholders(text: str) -> list[str]:
    return sorted(re.findall(r"%(?:\d+\$)?[sd]", text))


def check(texts: dict[str, set[str]]) -> int:
    failed = 0
    for language in REQUIRED:
        have = translations(language)
        missing = sorted(k for k in texts if k not in have)
        wrong = sorted(k for k in texts if k in have and placeholders(k) != placeholders(have[k]))
        for key in missing:
            print(f"MISSING    {key}   [{', '.join(sorted(texts[key]))}]")
        for key in wrong:
            print(f"BADFORMAT  {key}   (placeholders differ: {have[key]})")
        print(f"{language}: {len(texts)} texts, {len(missing)} missing, {len(wrong)} with mismatched placeholders")
        failed += len(missing) + len(wrong)
    return 1 if failed else 0


def update(texts: dict[str, set[str]], language: str) -> int:
    path = po_file(language)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(po.write(language, "nplurals=2; plural=(n != 1);", {}), encoding="utf-8")
    source = path.read_text(encoding="utf-8")
    have = po.read(source)
    listed = {line[6:] for line in source.split("\n") if line.startswith("msgid ")}
    new = sorted(k for k in texts if k not in have and po.quote(k) not in listed)
    if new:
        path.write_text(source.rstrip("\n") + "\n" + "".join(f'\nmsgid {po.quote(k)}\nmsgstr ""\n' for k in new), encoding="utf-8")
    print(f"{len(new)} texts added to {path.relative_to(ROOT)}; fill in every empty msgstr")
    return 0


def status(texts: dict[str, set[str]]) -> int:
    for folder in sorted(p for p in LOCALE.iterdir() if po_file(p.name).is_file()):
        done = len(texts.keys() & translations(folder.name).keys())
        print(f"{folder.name:6} {done:5} of {len(texts)}  {100 * done // len(texts):3}%")
    return 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "check"
    texts = found()
    if command == "check":
        sys.exit(check(texts))
    elif command == "update":
        sys.exit(update(texts, sys.argv[2] if len(sys.argv) > 2 else "el"))
    elif command == "status":
        sys.exit(status(texts))
    elif command == "list":
        print(json.dumps({k: sorted(v) for k, v in sorted(texts.items())}, ensure_ascii=False, indent=1))
    else:
        print(__doc__)
        sys.exit(2)
