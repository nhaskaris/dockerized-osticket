import pytest
from django.db import transaction


@pytest.fixture(autouse=True)
def run_commit_hooks_at_once(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())
