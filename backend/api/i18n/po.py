"""Writing gettext .po files."""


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
