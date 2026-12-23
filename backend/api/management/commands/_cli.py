"""What the commands ported from osTicket's manage.php share: CSV in and out, and errors in plain words."""

import csv
import io
import sys
from contextlib import contextmanager
from pathlib import Path

from django.core.management.base import CommandError

from api.exports import safe_cell
from api.problems import Problem


def read(path: str | None) -> str:
    try:
        return Path(path).read_text(encoding="utf-8-sig") if path and path != "-" else sys.stdin.read().lstrip("﻿")
    except (OSError, UnicodeDecodeError) as exc:
        raise CommandError(f"cannot read {path or 'the input'}: {exc}") from None


def rows(text: str, columns: tuple[str, ...], aliases: dict | None = None) -> list[dict]:
    """CSV rows by column name, with a header naming the columns or with none and the columns in order."""
    lines = [row for row in csv.reader(io.StringIO(text), skipinitialspace=True) if any(c.strip() for c in row)]
    if not lines:
        raise CommandError("the file has no rows")
    names = {c.lower(): c for c in columns} | {k.lower(): v for k, v in (aliases or {}).items()}
    header = [names.get(cell.strip().lower()) for cell in lines[0]]
    if all(header):
        lines = lines[1:]
    else:
        header = list(columns)
    return [dict(zip(header, (c.strip() for c in row), strict=False)) for row in lines]


def write(command, path: str | None, header: list[str], lines) -> None:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([safe_cell(cell) for cell in line] for line in lines)
    if path and path != "-":
        Path(path).write_text(out.getvalue(), encoding="utf-8", newline="")
    else:
        command.stdout.write(out.getvalue(), ending="")


@contextmanager
def plain_errors(row: int | None = None):
    try:
        yield
    except Problem as exc:
        raise CommandError(f"row {row}: {exc.detail}" if row else str(exc.detail)) from None
