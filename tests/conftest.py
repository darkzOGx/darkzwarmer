"""Shared test fixtures.

The warmup uses a module-level sqlite path (database.DB_PATH). Tests must never
touch the real warmup.db, so `temp_db` repoints it at a throwaway file and
initializes the schema, then restores the original path afterwards.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    import database

    db_file = tmp_path / "warmup_test.db"
    monkeypatch.setattr(database, "DB_PATH", db_file)
    database.init_db()
    yield database
