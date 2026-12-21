import re
import sys

import pytest
from django.apps import apps
from django.conf import settings
from django.db import connection

from api import grants

# every write statement the application code (api/) sends during the test run: table -> privilege -> columns changed
WRITES: dict[str, dict[str, set[str]]] = {}
INSERT, UPDATE, DELETE = (re.compile(rf"\s*{verb}\s+[`\"]?(\w+)", re.I) for verb in (r"INSERT\s+INTO", "UPDATE", r"DELETE\s+FROM"))
SET_PART = re.compile(r"\bSET\b(.*?)(?:\bWHERE\b|$)", re.I | re.S)
SET_COLUMNS = re.compile(r"[`\"](\w+)[`\"]\s*=")


def _from_api_code() -> bool:
    frame = sys._getframe(2)
    while frame:
        name = frame.f_code.co_filename.replace("\\", "/")
        if "/backend/api/" in name:
            return True
        frame = frame.f_back
    return False


def _record_write(execute, sql, params, many, context):
    for verb, pattern in (("INSERT", INSERT), ("UPDATE", UPDATE), ("DELETE", DELETE)):
        found = pattern.match(sql)
        if found and _from_api_code():
            columns: set[str] = set()
            if verb == "UPDATE" and (part := SET_PART.search(sql)):
                columns = set(SET_COLUMNS.findall(part.group(1)))
            WRITES.setdefault(found.group(1), {}).setdefault(verb, set()).update(columns)
        if found:
            break
    return execute(sql, params, many, context)


@pytest.fixture(scope="session", autouse=True)
def watch_what_the_code_writes():
    connection.execute_wrappers.append(_record_write)
    yield
    connection.execute_wrappers.remove(_record_write)


def pytest_sessionfinish(session, exitstatus):
    """The database user only has the rights api/grants.py lists: a write anywhere else would fail on a real install."""
    prefix = settings.OST_TABLE_PREFIX
    uncovered = [f"{verb} {table}" + (f" ({', '.join(sorted(cols))})" if cols else "")
                 for table, ops in sorted(WRITES.items()) for verb, cols in sorted(ops.items())
                 if not grants.covered_by_list(table.removeprefix(prefix), verb, cols)]
    if uncovered:
        writer = session.config.get_terminal_writer()
        writer.line("")
        writer.line("The code writes where api/grants.py gives no right (add it there; tools/apply-grants.sh then gives it):", red=True)
        for item in uncovered:
            writer.line(f"  {item}", red=True)
        session.exitstatus = 1


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """The osTicket models are managed = False, so Django does not create their tables. For the tests they
    are created from the models in the throwaway SQLite database (the shape of the real tables is checked
    separately against tests/fixtures/osticket-schema.sql)."""
    with django_db_blocker.unblock(), connection.schema_editor() as editor:
        for model in apps.get_app_config("osticket").get_models():
            editor.create_model(model)


@pytest.fixture(autouse=True)
def clear_request_counters():
    """The per-client request limits live in the cache; every test starts with an empty one."""
    from django.core.cache import cache

    cache.clear()
