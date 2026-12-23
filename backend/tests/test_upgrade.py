import hashlib

import pytest

from api import upgrade
from api.upgrade import align, sql, tasks


def test_a_patch_is_cut_at_semicolons_outside_quotes_and_comments():
    text = "-- it's a comment;\n/* and; another's */\nUPDATE a SET b='x;y', c=\"it\\\"s;\";\n# last;\nDROP TABLE d;\n"
    assert sql.split(text) == ["UPDATE a SET b='x;y', c=\"it\\\"s;\"", "DROP TABLE d"]


@pytest.mark.parametrize("version", ["1.6 ST", "1.6 RC5", "1.6 RC1"])
def test_every_known_old_version_has_a_way_to_the_newest(monkeypatch, version):
    at = hashlib.md5(version.encode(), usedforsecurity=False).hexdigest()
    monkeypatch.setattr(upgrade, "signature", lambda: at)
    steps = upgrade.path()
    assert steps[-1].name[9:17] == upgrade.SCHEMA_SIGNATURE[:8]
    for step in steps:
        assert sql.split(step.read_text(encoding="utf-8", errors="replace"))


def test_every_data_step_belongs_to_a_patch():
    starts = {p.name[:8] for p in upgrade.PATCHES.glob("*.patch.sql")}
    assert len(tasks.TASKS) == 26  # PHP had one more, which only moved its own session into the database
    assert set(tasks.TASKS) <= starts


def test_the_newest_version_has_nothing_to_do_and_an_unknown_one_is_refused(monkeypatch):
    monkeypatch.setattr(upgrade, "signature", lambda: upgrade.SCHEMA_SIGNATURE)
    assert upgrade.path() == []
    monkeypatch.setattr(upgrade, "signature", lambda: "f" * 32)
    with pytest.raises(upgrade.UpgradeError, match="cannot be upgraded"):
        upgrade.path()


def test_old_field_columns_give_back_the_flags():
    # PHP's 1.9.6 patch turns these three into flags again
    assert tasks._old_field(0x3300 | 0x4400 | 0x20) == {"private": 0, "required": 1, "edit_mask": 1}
    assert tasks._old_field(0x3000) == {"private": 1, "required": 0, "edit_mask": 0}
    assert tasks._old_field(0x300 | 0x400) == {"private": 2, "required": 2, "edit_mask": 0}


def test_a_fresh_install_names_the_columns_an_upgraded_one_must_have():
    tables = align.fresh()
    assert "extra" in tables["thread_entry"][1]
    assert "status" in tables["webhook"][1]


def test_only_changes_that_keep_the_data_are_made():
    column = {"Type": "varchar(255)", "Null": "NO", "Key": ""}
    assert align._looser(column, "varchar(2048) NOT NULL")
    assert align._looser(column, "varchar(255) DEFAULT NULL")
    assert not align._looser(column, "varchar(64) NOT NULL")
    assert align._looser({"Type": "tinyint unsigned", "Null": "NO", "Key": ""}, "int unsigned NOT NULL")
