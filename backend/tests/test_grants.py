import io

import pytest
from django.apps import apps
from django.core.management import call_command

from api import grants

DB, PREFIX = "osticket", "ost_"


def held(*lines):
    return grants.parse(list(lines), DB, PREFIX)


def full_set(database="osticket"):
    return [f"GRANT SELECT ON `{database}`.* TO `u`@`%`"] + [
        line for line in (
            f"GRANT {', '.join(p)} ON `{database}`.`{PREFIX}{t}` TO `u`@`%`" for t, p in grants.TABLES.items())] + [
        f"GRANT UPDATE ({', '.join('`' + c + '`' for c in cols)}) ON `{database}`.`{PREFIX}{t}` TO `u`@`%`"
        for t, by in grants.COLUMNS.items() for cols in by.values()]


def test_every_listed_table_and_column_exists_in_the_models():
    tables = {m._meta.db_table: {f.column for f in m._meta.concrete_fields} for m in apps.get_app_config("osticket").get_models()}
    for table in [t for t in [*grants.TABLES, *grants.COLUMNS] if t not in grants.CREATED]:
        assert table in tables or PREFIX + table in tables or table.removeprefix(PREFIX) in {t.removeprefix(PREFIX) for t in tables}, table
    by_short = {t.removeprefix(PREFIX): cols for t, cols in tables.items()}
    for table, by_privilege in grants.COLUMNS.items():
        for columns in by_privilege.values():
            assert set(columns) <= by_short[table], set(columns) - by_short[table]


def test_the_staff_table_is_writable_only_column_by_column():
    columns = set(grants.COLUMNS["staff"]["UPDATE"])
    assert not columns & {"staff_id", "created", "lastlogin"}
    assert "UPDATE" not in grants.TABLES["staff"]


def test_a_user_with_every_listed_grant_misses_nothing():
    assert grants.missing(held(*full_set())) == []


def test_all_privileges_on_the_database_or_globally_is_enough():
    assert grants.missing(held("GRANT ALL PRIVILEGES ON `osticket`.* TO `u`@`%`")) == []
    assert grants.missing(held("GRANT ALL PRIVILEGES ON *.* TO `u`@`%`")) == []
    assert grants.missing(held("GRANT USAGE ON *.* TO `u`@`%`")) == grants.needs()


def test_a_table_level_grant_covers_its_columns_but_other_databases_and_prefixes_do_not():
    lines = [line for line in full_set() if "UPDATE (`assigned" not in line] + ["GRANT UPDATE ON `osticket`.`ost_staff` TO `u`@`%`"]
    assert grants.missing(held(*lines)) == []
    assert grants.missing(held(*full_set("other"))) == grants.needs()
    assert len(grants.missing(grants.parse(full_set(), DB, "xx_"))) == len(grants.needs()) - 1  # only the database-wide SELECT


def test_the_old_staff_grant_is_reported_as_missing_columns():
    lines = [line for line in full_set() if "UPDATE (`assigned" not in line] + [
        "GRANT UPDATE (`change_passwd`, `passwd`, `passwdreset`, `updated`) ON `osticket`.`ost_staff` TO `u`@`%`"]
    absent = grants.missing(held(*lines))
    assert {n.column for n in absent} == set(grants.COLUMNS["staff"]["UPDATE"]) - {"change_passwd", "passwd", "passwdreset", "updated"}
    assert {n.table for n in absent} == {"staff"}


def test_a_missing_privilege_is_found_and_escaped_database_names_are_read():
    lines = [line.replace("INSERT, DELETE ON `osticket`.`ost_attachment`", "INSERT ON `osticket`.`ost_attachment`") for line in full_set()]
    assert grants.missing(held(*lines)) == [grants.Need("DELETE", "attachment")]
    assert grants.missing(grants.parse(full_set("my_db"), "my_db", PREFIX)) == []
    assert grants.missing(grants.parse([line.replace("my_db", "my\\_db") for line in full_set("my_db")], "my_db", PREFIX)) == []


def test_statements_group_by_table_and_quote_the_account():
    out = grants.statements(grants.needs(), DB, PREFIX, "o'brien", "%")
    assert out[0] == "GRANT SELECT ON `osticket`.* TO 'o''brien'@'%';"
    assert "GRANT INSERT, UPDATE, DELETE ON `osticket`.`ost_ticket` TO 'o''brien'@'%';" in out
    staff = next(line for line in out if "`ost_staff`" in line)
    assert staff == "GRANT INSERT, DELETE ON `osticket`.`ost_staff` TO 'o''brien'@'%';"
    columns = next(line for line in out if "`ost_staff`" in line and "UPDATE (" in line)
    assert columns.startswith("GRANT UPDATE (`assigned_only`, `auto_refresh_rate`") and "`lastlogin`" not in columns
    only = grants.statements([grants.Need("DELETE", "attachment")], DB, "x_", "u", "h")
    assert only == ["GRANT DELETE ON `osticket`.`x_attachment` TO 'u'@'h';"]


@pytest.mark.django_db
def test_the_command_prints_every_statement(settings):
    settings.OST_TABLE_PREFIX = PREFIX
    out = io.StringIO()
    call_command("check_grants", "--sql", "--host", "10.0.%", stdout=out)
    text = out.getvalue()
    assert text.count("GRANT ") == len(grants.statements(grants.needs(), DB, PREFIX, "u", "h")) - len(grants.CREATED) and "@'10.0.%';" in text
    assert text.index("CREATE TABLE IF NOT EXISTS `") < text.index("GRANT INSERT ON")
    assert "ost_syslog" in text and "ost_ticket`" in text


def test_covered_by_list_is_what_the_code_watcher_uses():
    assert grants.covered_by_list("ticket", "UPDATE", {"isoverdue", "updated"})
    assert not grants.covered_by_list("ticket", "TRUNCATE", set())
    assert not grants.covered_by_list("staff", "UPDATE", {"lastlogin"}) and grants.covered_by_list("staff", "UPDATE", {"phone"})
    assert not grants.covered_by_list("note", "UPDATE", set()) and not grants.covered_by_list("config", "TRUNCATE", set())
