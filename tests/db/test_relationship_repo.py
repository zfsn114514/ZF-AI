"""关系仓储：方向性、唯一约束、排序、级联删除。

字段命名说明：core.models.Relationship 用 ``last_interaction``，
数据库列名为 ``last_interaction_at``，差异由 db 层的别名映射收敛，
测试用 ``field()`` 容错取值。
"""
from __future__ import annotations

import sqlite3

import pytest

from nexus_ai.db.repositories import RelationshipRepository
from nexus_ai.db.types import Character, Relationship

from .conftest import field

USER_SENTINEL = "__user__"


def make_rel(
    from_id: str = "char-1",
    to_id: str = "char-2",
    **kwargs,
) -> Relationship:
    payload = {
        "id": "",
        "from_character_id": from_id,
        "to_character_id": to_id,
    }
    payload.update(kwargs)
    return Relationship(**payload)


def test_upsert_then_get(db, character) -> None:
    saved = db.relationships.upsert(
        make_rel(
            affinity=0.8,
            trust=0.9,
            stage="friend",
            last_interaction="2026-11-21T10:00:00+00:00",
        )
    )
    assert saved.id
    fetched = db.relationships.get("char-1", "char-2")
    assert fetched is not None
    assert fetched.affinity == pytest.approx(0.8)
    assert fetched.trust == pytest.approx(0.9)
    assert fetched.stage == "friend"
    assert field(fetched, "last_interaction", "last_interaction_at") == (
        "2026-11-21T10:00:00+00:00"
    )
    # 时间戳由持久层维护在数据库中
    row = db.connections.connection.execute(
        "SELECT created_at, updated_at FROM relationships WHERE id = ?", (saved.id,)
    ).fetchone()
    assert row is not None and row["created_at"] and row["updated_at"]


def test_direction_is_independent(db, character) -> None:
    """A→B 与 B→A 是两条独立记录，互不影响（ADR-04）。"""
    db.characters.save(Character(id="char-2", name="乙"))
    db.relationships.upsert(make_rel("char-1", "char-2", affinity=0.9, stage="friend"))
    db.relationships.upsert(make_rel("char-2", "char-1", affinity=-0.4, stage="stranger"))

    ab = db.relationships.get("char-1", "char-2")
    ba = db.relationships.get("char-2", "char-1")
    assert ab is not None and ba is not None
    assert ab.id != ba.id
    assert ab.affinity == pytest.approx(0.9)
    assert ba.affinity == pytest.approx(-0.4)
    assert ab.stage == "friend" and ba.stage == "stranger"


def test_upsert_updates_same_direction(db, character) -> None:
    first = db.relationships.upsert(make_rel(affinity=0.1, stage="stranger"))
    second = db.relationships.upsert(make_rel(affinity=0.6, stage="close"))
    assert second.id == first.id  # 同一方向仍是同一条记录
    assert len(db.relationships.list_from("char-1")) == 1
    # created_at 保留首次写入时间，updated_at 刷新
    rows = db.connections.connection.execute(
        "SELECT created_at, updated_at FROM relationships WHERE id = ?", (first.id,)
    ).fetchone()
    assert rows is not None
    assert rows["created_at"] == field(first, "created_at", default=rows["created_at"])
    assert rows["updated_at"] >= rows["created_at"]
    assert second.affinity == pytest.approx(0.6)


def test_core_only_fields_roundtrip(db, character) -> None:
    """core.Relationship 独有的 interactions / note 必须落库不丢。"""
    db.relationships.upsert(
        make_rel(interactions=7, note="一起看过海", affinity=0.3)
    )
    fetched = db.relationships.get("char-1", "char-2")
    assert fetched is not None
    assert field(fetched, "interactions") == 7
    assert field(fetched, "note") == "一起看过海"


def test_unique_constraint_conflict(db, character) -> None:
    """绕过仓储直接 INSERT 同一 (from, to) 必须触发唯一约束。"""
    db.relationships.upsert(make_rel())
    with pytest.raises(sqlite3.IntegrityError):
        db.connections.connection.execute(
            "INSERT INTO relationships "
            "(id, from_character_id, to_character_id, affinity, trust, stage, "
            " last_interaction_at, interactions, note, created_at, updated_at) "
            "VALUES (?, ?, ?, 0.0, 0.5, 'stranger', '', 0, '', '', '')",
            ("another-id", "char-1", "char-2"),
        )


def test_check_constraints_reject_invalid_values(db, character) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.connections.connection.execute(
            "INSERT INTO relationships "
            "(id, from_character_id, to_character_id, affinity, trust, stage, "
            " last_interaction_at, interactions, note, created_at, updated_at) "
            "VALUES ('x', 'char-1', 'char-2', 1.5, 0.5, 'stranger', '', 0, '', '', '')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.connections.connection.execute(
            "INSERT INTO relationships "
            "(id, from_character_id, to_character_id, affinity, trust, stage, "
            " last_interaction_at, interactions, note, created_at, updated_at) "
            "VALUES ('y', 'char-1', 'char-2', 0.0, 0.5, 'unknown-stage', '', 0, '', '', '')"
        )


def test_to_character_may_be_user_sentinel(db, character) -> None:
    """to_character_id 无外键，允许指向用户哨兵 "__user__"。"""
    saved = db.relationships.upsert(make_rel("char-1", USER_SENTINEL, affinity=0.3))
    assert saved.to_character_id == USER_SENTINEL
    assert db.relationships.get("char-1", USER_SENTINEL) is not None


def test_list_from_and_list_to(db, character) -> None:
    db.characters.save(Character(id="char-3", name="丙"))
    db.relationships.upsert(make_rel("char-1", "char-2", affinity=0.2))
    db.relationships.upsert(make_rel("char-1", "char-3", affinity=0.7))
    db.relationships.upsert(make_rel("char-3", "char-1", affinity=0.5))

    from_list = db.relationships.list_from("char-1")
    assert [r.to_character_id for r in from_list] == ["char-3", "char-2"]  # affinity DESC
    to_list = db.relationships.list_to("char-1")
    assert [r.from_character_id for r in to_list] == ["char-3"]


def test_delete_removes_only_that_row(db, character) -> None:
    saved = db.relationships.upsert(make_rel())
    db.relationships.upsert(make_rel("char-1", USER_SENTINEL))
    db.relationships.delete(saved.id)
    assert db.relationships.get("char-1", "char-2") is None
    assert db.relationships.get("char-1", USER_SENTINEL) is not None


def test_delete_missing_is_silent(db) -> None:
    db.relationships.delete("no-such-id")  # 不抛异常


def test_foreign_key_cascade_on_character_delete(db, character) -> None:
    """from_character_id 有外键 → 角色硬删时级联清理；to 侧无外键 → 保留。"""
    db.characters.save(Character(id="char-2", name="乙"))
    db.relationships.upsert(make_rel("char-1", "char-2"))   # char-1 是发起方
    db.relationships.upsert(make_rel("char-2", "char-1"))   # char-1 是被指向方

    db.connections.connection.execute("DELETE FROM characters WHERE id = 'char-1'")

    assert db.relationships.get("char-1", "char-2") is None      # 级联删除
    assert db.relationships.get("char-2", "char-1") is not None  # 无外键，保留


def test_foreign_key_rejects_unknown_from_character(db) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.relationships.upsert(make_rel("ghost", "char-2"))


def test_protocol_conformance(db) -> None:
    assert isinstance(db.relationships, RelationshipRepository)
