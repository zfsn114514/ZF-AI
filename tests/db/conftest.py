"""tests/db 公共夹具。"""
from __future__ import annotations

from pathlib import Path

import pytest

from nexus_ai.db import Database
from nexus_ai.db.types import Character


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "nexus.db")
    yield database
    database.close()


@pytest.fixture()
def character(db: Database) -> Character:
    return db.characters.save(
        Character(id="char-1", name="Alice", persona="测试角色", tags=["demo"])
    )


def field(obj, *names, default=None):
    """按候选名依次取值——兼容 core.models 与 db 回退定义的字段命名差异。"""
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default
