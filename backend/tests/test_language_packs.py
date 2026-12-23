import pytest

from api.i18n import packs, po


def test_entries_keep_contexts_and_plurals():
    rule, found = packs.entries({
        "": "Language: xx\nPlural-Forms: nplurals=3; plural=(n%3);\n",
        "Open": "A", "verb\x04Open": "B", "%d Ticket": "old", "%d Ticket\0%d Tickets": "one\0few",
        "Empty": "", "0": {0: "zero"},
    })
    assert rule == "nplurals=3; plural=(n%3);"
    assert found == {("", "Open", None): ["A"], ("verb", "Open", None): ["B"],
                     ("", "%d Ticket", "%d Tickets"): ["one", "few"], ("", "0", None): ["zero"]}
    text = po.write("xx", rule, found)
    assert 'msgctxt "verb"\nmsgid "Open"\nmsgstr "B"' in text
    assert 'msgstr[2] "few"' in text  # a missing form repeats the last one


def test_po_escaping():
    assert po.quote('a "b" \\ c\nd\te') == '"a \\"b\\" \\\\ c\\nd\\te"'
    assert 'msgstr "x\\n"' in po.write("el", packs.DEFAULT_PLURALS, {("", "y\n", None): ["x"]})


def test_the_file_name_must_be_a_language(tmp_path):
    (tmp_path / "..x.phar").write_bytes(b"")
    with pytest.raises(ValueError):
        packs.convert(tmp_path / "..x.phar", tmp_path)


def test_what_is_written_is_read_back():
    entries = {("", 'a "b"\n', None): ['c \\ "d"\n'], ("menu", "Open", None): ["x"], ("", "%d T", "%d Ts"): ["one", "many"]}
    found = po.read(po.write("el", packs.DEFAULT_PLURALS, entries))
    assert found['a "b"\n'] == 'c \\ "d"\n' and found["menu\x04Open"] == "x" and found["%d T"] == "one"
    assert "Plural-Forms" in found[""]


def test_fuzzy_and_wrapped_entries():
    text = '#, fuzzy\nmsgid "a"\nmsgstr "no"\n\nmsgid ""\n"lo"\n"ng"\nmsgstr ""\n"yes"\n'
    assert po.read(text) == {"long": "yes"}
