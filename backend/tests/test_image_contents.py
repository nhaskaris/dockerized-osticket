"""The Docker image copies each package by name; one forgotten here failed only at start-up (api, once)."""

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def test_every_python_package_is_copied_into_the_image():
    copied = set(re.findall(r"^COPY --chown=root:root (\S+) \./\S*$", (BACKEND / "Dockerfile").read_text(), re.M))
    packages = {p.parent.name for p in BACKEND.glob("*/__init__.py") if p.parent.name not in {"tests", "tools"}}
    assert packages <= copied, f"not in the Dockerfile: {packages - copied}"
