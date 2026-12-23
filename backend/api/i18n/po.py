"""Reading and writing gettext .po files."""

import re

LINE = re.compile(r'(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)?\s*"(.*)"\s*')
ESCAPE = re.compile(r"\\(.)", re.S)
ESCAPED = {"n": "\n", "t": "\t", "r": "\r"}


def quote(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")
    return f'"{escaped}"'


def _like(source: str, translation: str) -> str:
    """msgfmt refuses a translation that starts or ends with a newline where the text does not, and the reverse."""
    head = "\n" if source.startswith("\n") else ""
    tail = "\n" if source.endswith("\n") else ""
    return head + translation.strip("\n") + tail


def write(language: str, plural_forms: str, entries: dict) -> str:
    """`entries` is {(context, text, plural text or None): [translation, ...]}."""
    count = int(plural_forms.partition("nplurals=")[2].partition(";")[0] or 2)
    header = f"Language: {language}\nContent-Type: text/plain; charset=UTF-8\nPlural-Forms: {plural_forms}\n"
    out = ['msgid ""', f"msgstr {quote(header)}"]
    for (context, text, plural), forms in sorted(entries.items(), key=lambda item: (item[0][0], item[0][1])):
        out.append("")
        if context:
            out.append(f"msgctxt {quote(context)}")
        out.append(f"msgid {quote(text)}")
        if plural is None:
            out.append(f"msgstr {quote(_like(text, forms[0]))}")
            continue
        out.append(f"msgid_plural {quote(plural)}")
        forms = (forms + forms[-1:] * count)[:count]
        out += [f"msgstr[{n}] {quote(_like(text if n == 0 else plural, form))}" for n, form in enumerate(forms)]
    return "\n".join(out) + "\n"


def _unquote(text: str) -> str:
    return ESCAPE.sub(lambda m: ESCAPED.get(m[1], m[1]), text)


def _entries(text: str):
    """(key, the entry's lines by keyword) of every entry in use: those marked fuzzy are left out, as msgfmt does."""
    for block in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n")):
        parts: dict[str, str] = {}
        current, fuzzy = "", False
        for line in block.split("\n"):
            if line.startswith("#"):
                fuzzy = fuzzy or (line.startswith("#,") and "fuzzy" in line)
                continue
            if match := LINE.fullmatch(line.strip()):
                current = match[1] or current
                parts[current] = parts.get(current, "") + _unquote(match[2])
        if "msgid" not in parts or (fuzzy and parts["msgid"]):
            continue
        yield f"{parts['msgctxt']}\x04{parts['msgid']}" if "msgctxt" in parts else parts["msgid"], parts


def read(text: str) -> dict[str, str]:
    """{text: translation}; the header is under "", a text with a context under "context\\x04text", a plural gives its
    first form."""
    return {key: value for key, parts in _entries(text) if (value := parts.get("msgstr") or parts.get("msgstr[0]"))}


def plurals(text: str) -> dict[str, list[str]]:
    """{singular text: its forms in the language's order} of the fully translated plural entries."""
    found = {}
    for key, parts in _entries(text):
        forms = [parts[k] for k in sorted((k for k in parts if k.startswith("msgstr[")), key=lambda k: int(k[7:-1]))]
        if forms and all(forms):
            found[key] = forms
    return found
