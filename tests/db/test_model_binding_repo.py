"""模型绑定仓储：upsert 覆盖、删除、外键级联。"""
from __future__ import annotations

import sqlite3

import pytest

from nexus_ai.db.repositories import ModelBindingRepository
from nexus_ai.db.types import ModelBinding

from .conftest import field


def test_upsert_then_get(db, character) -> None:
    saved = db.bindings.upsert(
        ModelBinding(
            character_id="char-1",
            provider_id="prov-1",
            model_id="deepseek-chat",
            temperature=0.3,
            max_tokens=4096,
        )
    )
    assert saved.character_id == "char-1"
    fetched = db.bindings.get("char-1")
    assert fetched is not None
    assert fetched.provider_id == "prov-1"
    assert fetched.model_id == "deepseek-chat"
    assert fetched.temperature == pytest.approx(0.3)
    assert fetched.max_tokens == 4096


def test_upsert_overwrites_same_character(db, character) -> None:
    db.bindings.upsert(
        ModelBinding(character_id="char-1", provider_id="p1", model_id="m1")
    )
    updated = db.bindings.upsert(
        ModelBinding(
            character_id="char-1", provider_id="p2", model_id="m2",
            temperature=1.2, max_tokens=1024,
        )
    )
    assert updated.provider_id == "p2"
    assert updated.model_id == "m2"
    assert updated.temperature == pytest.approx(1.2)
    assert updated.max_tokens == 1024
    rows = db.connections.connection.execute(
        "SELECT COUNT(*) FROM character_model_bindings"
    ).fetchone()[0]
    assert rows == 1


def test_get_missing_returns_none(db) -> None:
    assert db.bindings.get("ghost") is None


def test_core_source_field_roundtrips(db, character) -> None:
    """core.ModelBinding.source 必须落库不丢。"""
    db.bindings.upsert(
        ModelBinding(character_id="char-1", provider_id="p1", source="fallback")
    )
    fetched = db.bindings.get("char-1")
    assert fetched is not None
    assert field(fetched, "source") == "fallback"


def test_updated_at_maintained_in_database(db, character) -> None:
    saved = db.bindings.upsert(ModelBinding(character_id="char-1"))
    row = db.connections.connection.execute(
        "SELECT updated_at FROM character_model_bindings WHERE character_id = ?",
        (saved.character_id,),
    ).fetchone()
    assert row is not None and row["updated_at"]


def test_delete_removes_binding(db, character) -> None:
    db.bindings.upsert(ModelBinding(character_id="char-1"))
    db.bindings.delete("char-1")
    assert db.bindings.get("char-1") is None


def test_delete_missing_is_silent(db) -> None:
    db.bindings.delete("no-such-id")


def test_foreign_key_rejects_unknown_character(db) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.bindings.upsert(ModelBinding(character_id="ghost"))


def test_foreign_key_cascade_on_character_delete(db, character) -> None:
    db.bindings.upsert(ModelBinding(character_id="char-1"))
    db.connections.connection.execute("DELETE FROM characters WHERE id = 'char-1'")
    assert db.bindings.get("char-1") is None


def test_protocol_conformance(db) -> None:
    assert isinstance(db.bindings, ModelBindingRepository)
