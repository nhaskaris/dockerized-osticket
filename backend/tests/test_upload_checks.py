import pytest

from api import files
from api.problems import Problem

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("name", ["a.php", "a.php.pdf", "a.PhP .pdf", "a.pdf.exe", "setup.exe.zip", "run.com", "page.html",
                                  "a.php.", "a\u202efdp.txt", "a.unknown", "noending"])
def test_dangerous_and_unlisted_names_are_refused(name):
    with pytest.raises(Problem):
        files.store(name, b"%PDF-1.7", "application/octet-stream")


@pytest.mark.parametrize(("name", "data"), [
    ("a.pdf", b"not a pdf"), ("a.png", b"hello"), ("a.docx", b"hello"), ("notes.txt", b"MZ\x90\x00\x03\x00"), ("a.log", b"\x7fELF\x02")])
def test_content_must_fit_the_name(name, data):
    with pytest.raises(Problem):
        files.store(name, data, "application/octet-stream")


@pytest.mark.parametrize(("name", "data", "mime"), [
    ("mail.example.com.png", b"\x89PNG\r\n", "image/png"), ("shot.jpg", b"\x89PNG\r\n", "image/jpeg"),
    ("report.pdf", b"%PDF-1.7", "application/pdf"), ("error.log", b"MZ is only text here", "text/plain"),
    ("sheet.xls", b"<?xml version='1.0'?>", "application/vnd.ms-excel"), ("image001", b"GIF89a", "image/gif")])
def test_ordinary_files_are_kept(name, data, mime):
    assert files.store(name, data, mime).pk
