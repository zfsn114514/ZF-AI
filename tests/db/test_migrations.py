"""迁移机制测试：建表、版本记录、可重复执行、表结构符合规格、WAL。"""
from __future__ import annotations

import sqlite3

import nexus_ai.db.migrations as migrations_module
from nexus_ai.db import Database
from nexus_ai.db.types import Character, ChatMessage

#: 当前 schema 版本（跟随迁移链：v1 基线 + v2 记忆 + v3 关系/绑定
#: + v4 生活 + v5 漂移修复；新增迁移不必改这里）
CURRENT_SCHEMA_VERSION = max(m.version for m in migrations_module.MIGRATIONS)

EXPECTED_COLUMNS = {
    "characters": {
        "id", "name", "persona", "greeting", "tags_json", "avatar_color",
        "model_id", "created_at", "updated_at", "is_deleted",
    },
    "chat_messages": {
        "id", "character_id", "role", "content", "created_at", "metadata_json",
    },
    "providers": {
        "id", "name", "provider_type", "base_url", "api_key", "model_id", "enabled",
    },
    "settings_kv": {"key", "value_json"},
    "memories": {
        "id", "character_id", "content", "kind", "importance", "source",
        "created_at", "updated_at", "last_accessed_at", "is_deleted",
    },
    "relationships": {
        "id", "from_character_id", "to_character_id", "affinity", "trust",
        "stage", "last_interaction_at", "created_at", "updated_at",
    },
    "character_model_bindings": {
        "character_id", "provider_id", "model_id", "temperature",
        "max_tokens", "updated_at",
    },
    "journals": {
        "id", "character_id", "entry_date", "content", "mood", "source",
        "created_at", "updated_at", "is_deleted",
    },
    "sim_clock": {
        "character_id", "virtual_now", "last_real_time", "speed", "updated_at",
    },
    "sim_events": {
        "id", "character_id", "at", "kind", "summary", "created_at",
    },
}


def test_fresh_init_creates_all_tables(db: Database) -> None:
    conn = sqlite3.connect(str(db.connections._path))
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()
    assert {
        "characters", "chat_messages", "providers", "settings_kv",
        "memories", "relationships", "character_model_bindings",
        "journals", "sim_clock", "sim_events",
        "schema_migrations",
    } <= tables


def test_migration_version_is_recorded(db: Database) -> None:
    assert db.version() == CURRENT_SCHEMA_VERSION
    conn = sqlite3.connect(str(db.connections._path))
    try:
        rows = list(
            conn.execute("SELECT version, name FROM schema_migrations ORDER BY version")
        )
    finally:
        conn.close()
    assert [row[0] for row in rows] == list(range(1, CURRENT_SCHEMA_VERSION + 1))
    assert rows[0] == (1, "initial schema")


def test_schema_columns_match_spec(db: Database) -> None:
    conn = sqlite3.connect(str(db.connections._path))
    try:
        for table, expected in EXPECTED_COLUMNS.items():
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            assert expected <= columns, table
    finally:
        conn.close()


def test_migrate_is_repeatable_and_preserves_data(tmp_path, db: Database) -> None:
    saved = db.characters.save(Character(id="persist-1", name="幸存者"))
    db.messages.append(saved.id, ChatMessage(id="", role="user", content=" survives "))

    # 重复初始化 + 重复 migrate 均幂等，且不破坏已有数据
    again = Database(str(tmp_path / "nexus.db"))
    try:
        assert again.version() == CURRENT_SCHEMA_VERSION
        again.migrate()
        assert again.version() == CURRENT_SCHEMA_VERSION
        fetched = again.characters.get(saved.id)
        assert fetched is not None and fetched.name == "幸存者"
        assert again.messages.count(saved.id) == 1
    finally:
        again.close()


def test_wal_mode_enabled(db: Database) -> None:
    conn = db.connections.connection
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
