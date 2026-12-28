"""The committed zips are what people download, so each must hold exactly what its folder holds."""

import zipfile
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"


@pytest.mark.parametrize("folder", sorted(p for p in PLUGINS.iterdir() if p.is_dir()), ids=lambda p: p.name)
def test_zip_matches_its_source(folder):
    files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store"}
    with zipfile.ZipFile(PLUGINS / f"{folder.name}.zip") as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == files, \
            f"run: python -m osticket_plugin pack plugins/{folder.name}"
