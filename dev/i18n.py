#!/usr/bin/env python3
"""
Translations of the texts written in the code (standard library only).

  dev/i18n.py check          texts without Greek, or with other %s placeholders than the English (the pre-push check)
  dev/i18n.py update [lang]  add the missing texts, empty, to the language's .po file (default: el)
  dev/i18n.py status         how much of each language is translated
  dev/i18n.py list           every text and the files it is in (JSON)

Collected: t('...') and tn('one', 'many', n) in frontend/src, and in backend/api the messages given to Problem(), invalid(), ValidationError()
and the like, say("... %s", value) for one built from values, tr("...") and N_("...") (marks a text translated later). The translations are in backend/locale/<code>/LC_MESSAGES/django.po.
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
PLURAL = re.compile(r"""\btn\(\s*('(?:[^'\\]|\\.)*')\s*,\s*('(?:[^'\\]|\\.)*')""")
QUOTED = re.compile(r"\bt\(\s*('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")")

spec = importlib.util.spec_from_file_location("po", ROOT / "backend" / "api" / "i18n" / "po.py")
po = importlib.util.module_from_spec(spec)
spec.loader.exec_module(po)


# functions whose argument at this position is a message for the user
MESSAGE_ARG = {"t": 0, "tr": 0, "say": 0, "N_": 0, "Problem": 2, "invalid": 1, "_bad": 0, "_fail": 1, "_invalid": 0, "fail": -1,
               "clean_name": 1, "ValidationError": 0}
MESSAGE_NAMES = {"message", "msg", "error", "unknown"}


def literals(node, built: list) -> list[str]:
    """The fixed texts a message expression can be; a text built from values is noted in `built`."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) and re.search(r"[A-Za-z]{2}", node.value) else []
    if isinstance(node, ast.IfExp):
        return literals(node.body, built) + literals(node.orelse, built)
    if isinstance(node, ast.BoolOp):
        return [s for value in node.values for s in literals(value, built)]
    if isinstance(node, ast.Dict):
        return [s for value in node.values for s in literals(value, built)]
    if isinstance(node, (ast.List, ast.Tuple)):
        return [s for value in node.elts for s in literals(value, built)]
    if isinstance(node, ast.JoinedStr) and any(isinstance(p, ast.Constant) and re.search(r"[A-Za-z]{3}", p.value) for p in node.values):
        built.append(node.lineno)
    return []


def server_messages(tree, built: list) -> list[str]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            at = MESSAGE_ARG.get(name)
            if at is not None and -len(node.args) <= at < len(node.args):
                out += literals(node.args[at], built)
            for keyword in node.keywords:
                if keyword.arg == "error_messages":
                    out += literals(keyword.value, built)
        elif isinstance(node, ast.Assign):
            target = node.targets[0]
            if ((isinstance(target, ast.Name) and target.id in MESSAGE_NAMES)
                    or (isinstance(target, ast.Subscript) and getattr(target.value, "id", "") == "errors")):
                out += literals(node.value, built)
    return out


def found(problems: list | None = None) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}

    def add(text: str, path: Path) -> None:
        out.setdefault(text, set()).add(str(path.relative_to(ROOT)))

    for path in sorted((ROOT / "frontend" / "src").glob("*.ts*")):
        if path.name != "i18n.ts":
            for match in QUOTED.finditer(path.read_text(encoding="utf-8")):
                add(re.sub(r"\\(['\"\\])", r"\1", match[1][1:-1]), path)
    for path in sorted((ROOT / "backend" / "api").rglob("*.py")):
        if "management" in path.parts or "i18n" in path.parts:  # command line only
            continue
        built: list[int] = []
        for text in server_messages(ast.parse(path.read_text(encoding="utf-8")), built):
            add(text, path)
        if problems is not None:
            problems += [f"{path.relative_to(ROOT)}:{line}" for line in built]
    return out


def found_plurals() -> dict[str, str]:
    """{singular: plural} of the tn('...', '...', n) calls."""
    out = {}
    for path in sorted((ROOT / "frontend" / "src").glob("*.ts*")):
        if path.name == "i18n.ts":
            continue
        for one, many in PLURAL.findall(path.read_text(encoding="utf-8")):
            out[one[1:-1].replace("\\'", "'")] = many[1:-1].replace("\\'", "'")
    return out


def po_file(language: str) -> Path:
    return LOCALE / language / "LC_MESSAGES" / "django.po"


def translations(language: str) -> dict[str, str]:
    path = po_file(language)
    return po.read(path.read_text(encoding="utf-8")) if path.is_file() else {}


def placeholders(text: str) -> list[str]:
    return sorted(re.findall(r"%(?:\d+\$)?[sd]", text))


def check(texts: dict[str, set[str]], built: list[str] = ()) -> int:
    failed = len(built)
    for place in built:
        print(f"UNMARKED   {place}   (a message built from values: use say(\"... %s\", value))")
    for language in REQUIRED:
        have = translations(language)
        missing = sorted(k for k in texts if k not in have)
        wrong = sorted(k for k in texts if k in have and placeholders(k) != placeholders(have[k]))
        for key in missing:
            print(f"MISSING    {key}   [{', '.join(sorted(texts[key]))}]")
        for key in wrong:
            print(f"BADFORMAT  {key}   (placeholders differ: {have[key]})")
        print(f"{language}: {len(texts)} texts, {len(missing)} missing, {len(wrong)} with mismatched placeholders")
        source = po_file(language).read_text(encoding="utf-8")
        count = int(re.search(r"nplurals=(\d+)", source)[1])
        counted = po.plurals(source)
        for one, many in sorted(found_plurals().items()):
            if len(counted.get(one, [])) != count:
                print(f"MISSING    {one}   (needs msgid_plural with {count} forms)")
                failed += 1
            elif any(placeholders(form) != placeholders(many) for form in counted[one]):
                print(f"BADFORMAT  {one}   (a plural form has other placeholders)")
                failed += 1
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
    built: list[str] = []
    texts = found(built)
    if command == "check":
        sys.exit(check(texts, built))
    elif command == "update":
        sys.exit(update(texts, sys.argv[2] if len(sys.argv) > 2 else "el"))
    elif command == "status":
        sys.exit(status(texts))
    elif command == "list":
        print(json.dumps({k: sorted(v) for k, v in sorted(texts.items())}, ensure_ascii=False, indent=1))
    else:
        print(__doc__)
        sys.exit(2)
