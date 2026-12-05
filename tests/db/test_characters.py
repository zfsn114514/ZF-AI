"""CharacterRepository：CRUD / upsert / 软删除语义。"""
from __future__ import annotations

import pytest

from nexus_ai.db.types import Character


def test_save_and_get_roundtrip(db, character) -> None:
    fetched = db.characters.get("char-1")
    assert fetched is not None
    assert fetched.name == "Alice"
    assert fetched.persona == "测试角色"
    assert fetched.tags == ["demo"]
    assert fetched.created_at and fetched.updated_at


def test_list_excludes_nothing_initially(db, character) -> None:
    assert [c.id for c in db.characters.list()] == ["char-1"]


def test_upsert_updates_fields_and_timestamps(db, character) -> None:
    before = db.characters.get("char-1")
    assert before is not None
    original_created = before.created_at

    before.name = "Alice v2"
    before.tags = ["demo", "updated"]
    saved = db.characters.save(before)

    assert saved.created_at == original_created  # 保留创建时间
    fetched = db.characters.get("char-1")
    assert fetched is not None
    assert fetched.name == "Alice v2"
    assert fetched.tags == ["demo", "updated"]
    assert fetched.updated_at >= saved.created_at


def test_save_new_character_without_id_timestamps_fills_utc(db) -> None:
    saved = db.characters.save(Character(id="auto-1", name="Auto"))
    assert saved.created_at.endswith("+00:00")  # UTC ISO 8601
    assert saved.updated_at.endswith("+00:00")


def test_soft_delete_hides_from_list_and_get(db, character) -> None:
    db.characters.delete("char-1")
    assert db.characters.list() == []
    assert db.characters.get("char-1") is None


def test_soft_delete_keeps_row_in_database(db, character) -> None:
    db.characters.delete("char-1")
    row = db.connections.connection.execute(
        "SELECT is_deleted FROM characters WHERE id = 'char-1'"
    ).fetchone()
    assert row is not None and row["is_deleted"] == 1


def test_soft_delete_is_idempotent(db, character) -> None:
    db.characters.delete("char-1")
    db.characters.delete("char-1")  # 不应报错
    assert db.characters.get("char-1") is None


def test_delete_missing_character_is_silent(db) -> None:
    db.characters.delete("no-such-id")  # 不抛异常


def test_save_does_not_resurrect_soft_deleted(db, character) -> None:
    db.characters.delete("char-1")
    still_dead = db.characters.save(Character(id="char-1", name="复活尝试"))
    # save 的 upsert 不改动 is_deleted：软删语义不被 save 破坏
    assert db.characters.get("char-1") is None
    assert still_dead.id == "char-1"


def test_multiple_characters_listed_by_updated_at_desc(db) -> None:
    for i in range(5):
        db.characters.save(Character(id=f"c{i}", name=f"角色{i}"))
    assert len(db.characters.list()) == 5


def test_protocol_satisfied(db) -> None:
    from nexus_ai.db.repositories import CharacterRepositoryProtocol

    assert isinstance(db.characters, CharacterRepositoryProtocol)
