"""The osTicket models against the real table definitions (tests/fixtures/osticket-schema.sql, a `mysqldump
--no-data` of an installed osTicket 1.18.5 database). No database needed: the dump is read as text. It fails when
a model has a column the table does not have, misses one, or disagrees on its kind, length or NULL."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.apps import apps
from django.core.management import call_command

BACKEND = Path(__file__).resolve().parents[1]
SCHEMA = (BACKEND / "tests" / "fixtures" / "osticket-schema.sql").read_text(encoding="utf-8")
PREFIX = "ost_"

TABLE = re.compile(r"CREATE TABLE `(?P<name>[^`]+)` \((?P<body>.*?)\n\) ENGINE", re.S)
COLUMN = re.compile(r"^\s*`(?P<name>[^`]+)` (?P<type>[a-z]+)(?:\((?P<arg>[^)]*)\))?(?P<rest>.*?),?$")


def parse_schema():
    tables = {}
    for m in TABLE.finditer(SCHEMA):
        columns, pk = {}, []
        for line in m.group("body").split("\n"):
            if line.strip().startswith("PRIMARY KEY"):
                pk = re.findall(r"`([^`]+)`", line)
            elif line.strip().startswith(("KEY", "UNIQUE KEY", "CONSTRAINT", "FULLTEXT")):
                continue
            elif (c := COLUMN.match(line)):
                columns[c["name"]] = {
                    "type": c["type"],
                    "arg": c["arg"],
                    "null": "NOT NULL" not in c["rest"],
                }
        tables[m.group("name")] = {"columns": columns, "pk": pk}
    return tables


DB = parse_schema()
INT = {"int", "bigint", "smallint", "tinyint", "mediumint"}
TEXT = {"text", "mediumtext", "longtext", "tinytext"}
CHAR = {"varchar", "char", "enum"}
DATETIME = {"datetime", "timestamp"}
BLOB = {"blob", "longblob", "mediumblob", "tinyblob"}


def family(db_type):
    for name, members in (("int", INT), ("text", TEXT), ("char", CHAR), ("datetime", DATETIME), ("blob", BLOB)):
        if db_type in members:
            return name
    return db_type


def model_family(field):
    kind = (field.target_field if field.is_relation else field).get_internal_type()
    if "Integer" in kind or kind in ("AutoField", "BooleanField", "BigAutoField"):
        return "int"
    names = {"CharField": "char", "TextField": "text", "DateTimeField": "datetime", "BinaryField": "blob",
             "DateField": "date", "TimeField": "time"}
    return names.get(kind, kind)


MODELS = list(apps.get_app_config("osticket").get_models())


def test_every_table_of_the_dump_has_a_model_and_the_other_way_round():
    modelled = {m._meta.db_table for m in MODELS}
    assert modelled == set(DB), f"only in models: {modelled - set(DB)}, only in the dump: {set(DB) - modelled}"


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_columns_kinds_lengths_and_nulls_match_the_table(model):
    table = DB[model._meta.db_table]
    columns = {f.column: f for f in model._meta.concrete_fields}
    assert set(columns) == set(table["columns"]), (
        f"{model.__name__}: only in the model {set(columns) - set(table['columns'])}, "
        f"only in the table {set(table['columns']) - set(columns)}"
    )
    for name, field in columns.items():
        col = table["columns"][name]
        assert model_family(field) == family(col["type"]), f"{model.__name__}.{name}: {col['type']} vs {field}"
        if col["type"] == "varchar":
            assert field.max_length == int(col["arg"]), f"{model.__name__}.{name}: length"
        zero_none = getattr(field, "zero_means_none", False)
        if zero_none:
            assert not col["null"], f"{name} is a 0-means-none relation but the column allows NULL"
        else:
            assert field.null == col["null"], f"{model.__name__}.{name}: null is {col['null']} in the table"


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_primary_key_matches_the_table(model):
    pk = model._meta.pk
    model_pk = [f.column for f in pk.fields] if hasattr(pk, "fields") else [pk.column]
    assert model_pk == DB[model._meta.db_table]["pk"]


@pytest.mark.django_db
def test_no_model_creates_or_alters_a_table():
    assert all(not m._meta.managed for m in MODELS)
    assert not (BACKEND / "osticket" / "migrations").exists()
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)


def test_tables_carry_the_default_prefix():
    assert all(m._meta.db_table.startswith(PREFIX) for m in MODELS)


def test_another_prefix_is_applied_from_the_environment():
    code = (
        "import django; django.setup(); from osticket.models import Ticket, ThreadEntry; "
        "print(Ticket._meta.db_table, ThreadEntry._meta.db_table)"
    )
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings_test", "OST_TABLE_PREFIX": "xx_"}
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=BACKEND, capture_output=True, text=True,
                         check=True)
    assert out.stdout.split() == ["xx_ticket", "xx_thread_entry"]


def test_django_system_checks_pass_for_the_models():
    """pytest does not run the checks that catch e.g. null=True inside a composite key; the deployment does."""
    call_command("check", "osticket", verbosity=0)
