"""日记仓储：CRUD、软删除、排序、白名单更新、外键级联。

字段命名说明：core.models.JournalEntry 暂无 source / updated_at，
持久层在数据库列中保留二者；source 通过 add(..., source=) 显式传入。
"""
from __future__ import annotations

import sqlite3

import pytest

from nexus_ai.db.repositories import JournalRepository
from nexus_ai.db.types import Character, JournalEntry

from .conftest import field


def make_entry(
    character_id: str = "char-1",
    entry_date: str = "2026-11-21",
    content: str = "今天写代码到很晚",
    **kwargs,
) -> JournalEntry:
    payload = {
        "id": "",
        "character_id": character_id,
        "entry_date": entry_date,
        "content": content,
    }
    payload.update(kwargs)
    return JournalEntry(**payload)


def test_add_then_get(db, character) -> None:
    saved = db.journals.add(make_entry(mood="疲惫"))
    assert saved.id
    assert saved.created_at
    fetched = db.journals.get(saved.id)
    assert fetched is not None
    assert fetched.content == "今天写代码到很晚"
    assert fetched.mood == "疲惫"
    assert fetched.entry_date == "2026-11-21"


def test_source_defaults_to_auto_and_accepts_explicit_value(db, character) -> None:
    auto_entry = db.journals.add(make_entry(content="自动生成"))
    manual_entry = db.journals.add(make_entry(content="手动添加"), source="manual")

    def source_of(entry_id: str) -> str:
        row = db.connections.connection.execute(
            "SELECT source FROM journals WHERE id = ?", (entry_id,)
        ).fetchone()
        assert row is not None
        return str(row["source"])

    assert source_of(auto_entry.id) == "auto"
    assert source_of(manual_entry.id) == "manual"


def test_list_sorted_by_entry_date_desc(db, character) -> None:
    db.journals.add(make_entry(entry_date="2026-11-19", content="第一天"))
    db.journals.add(make_entry(entry_date="2026-11-21", content="第三天"))
    db.journals.add(make_entry(entry_date="2026-11-20", content="第二天"))

    entries = db.journals.list("char-1")
    assert [e.content for e in entries] == ["第三天", "第二天", "第一天"]


def test_list_respects_limit(db, character) -> None:
    for day in range(5):
        db.journals.add(make_entry(entry_date=f"2026-11-{16 + day:02d}", content=f"d{day}"))
    assert len(db.journals.list("char-1", limit=2)) == 2
    assert db.journals.list("char-1", limit=2)[0].content == "d4"


def test_list_is_scoped_to_character(db, character) -> None:
    db.characters.save(Character(id="char-2", name="乙"))
    db.journals.add(make_entry("char-1", content="甲的日记"))
    db.journals.add(make_entry("char-2", content="乙的日记"))
    assert [e.content for e in db.journals.list("char-1")] == ["甲的日记"]


def test_update_whitelist_and_returns_new_state(db, character) -> None:
    saved = db.journals.add(make_entry())
    updated = db.journals.update(saved.id, {"content": "改写后的内容", "mood": "平静"})
    assert updated is not None
    assert updated.content == "改写后的内容"
    assert updated.mood == "平静"
    assert updated.entry_date == "2026-11-21"  # 未变更


def test_update_ignores_non_whitelisted_columns(db, character) -> None:
    saved = db.journals.add(make_entry())
    # character_id / created_at / is_deleted 不在白名单内，必须被忽略
    updated = db.journals.update(
        saved.id,
        {"character_id": "char-hacked", "created_at": "1999-01-01T00:00:00+00:00"},
    )
    assert updated is not None
    assert updated.character_id == "char-1"
    assert updated.created_at == saved.created_at


def test_update_can_change_source_column(db, character) -> None:
    saved = db.journals.add(make_entry())
    db.journals.update(saved.id, {"source": "manual"})
    row = db.connections.connection.execute(
        "SELECT source FROM journals WHERE id = ?", (saved.id,)
    ).fetchone()
    assert row is not None and row["source"] == "manual"


def test_update_unknown_entry_returns_none(db) -> None:
    assert db.journals.update("no-such-id", {"content": "x"}) is None


def test_soft_delete_hides_entry_but_keeps_row(db, character) -> None:
    saved = db.journals.add(make_entry())
    db.journals.delete(saved.id)
    assert db.journals.get(saved.id) is None
    assert db.journals.list("char-1") == []
    row = db.connections.connection.execute(
        "SELECT is_deleted FROM journals WHERE id = ?", (saved.id,)
    ).fetchone()
    assert row is not None and row["is_deleted"] == 1


def test_soft_delete_is_idempotent(db, character) -> None:
    saved = db.journals.add(make_entry())
    db.journals.delete(saved.id)
    db.journals.delete(saved.id)  # 不抛异常
    assert db.journals.get(saved.id) is None


def test_delete_missing_is_silent(db) -> None:
    db.journals.delete("no-such-id")


def test_source_check_constraint(db, character) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.journals.add(make_entry(), source="unknown-source")


def test_foreign_key_rejects_unknown_character(db) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.journals.add(make_entry("ghost"))


def test_foreign_key_cascade_on_character_delete(db, character) -> None:
    db.journals.add(make_entry())
    db.connections.connection.execute("DELETE FROM characters WHERE id = 'char-1'")
    assert db.journals.list("char-1") == []
    count = db.connections.connection.execute("SELECT COUNT(*) FROM journals").fetchone()[0]
    assert count == 0


def test_protocol_conformance(db) -> None:
    assert isinstance(db.journals, JournalRepository)
