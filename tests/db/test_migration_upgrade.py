"""升级路径测试：老库（v1/v2）升级到最新版本不丢数据，重复 migrate 幂等。"""
from __future__ import annotations

import sqlite3

import nexus_ai.db.migrations as migrations_module
from nexus_ai.db import Database
from nexus_ai.db.types import Character, Memory

#: 当前 schema 版本（跟随迁移链，新增迁移不必改这里）
CURRENT_VERSION = max(m.version for m in migrations_module.MIGRATIONS)


def _schema_snapshot(db: Database) -> list[tuple]:
    rows = db.connections.connection.execute(
        "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
    ).fetchall()
    return [(row["type"], row["name"], row["sql"]) for row in rows]


def test_v2_library_upgrades_to_v4_and_keeps_memories(tmp_path, monkeypatch) -> None:
    """模拟 v2 老库：先只跑 v1/v2 迁移并写入记忆，再升级到 v4。"""
    db_path = tmp_path / "legacy-v2.db"
    original = list(migrations_module.MIGRATIONS)

    monkeypatch.setattr(migrations_module, "MIGRATIONS", original[:2])
    legacy = Database(str(db_path))
    assert legacy.version() == 2
    legacy.characters.save(Character(id="char-lin", name="林"))
    legacy.memories.add(
        Memory(id="mem-1", character_id="char-lin", content="林喜欢喝美式咖啡")
    )
    legacy.close()

    # 恢复完整迁移链 → 升级
    monkeypatch.setattr(migrations_module, "MIGRATIONS", original)
    upgraded = Database(str(db_path))
    try:
        assert upgraded.version() == CURRENT_VERSION
        # 记忆数据不丢
        assert upgraded.memories.count("char-lin") == 1
        memories = upgraded.memories.list("char-lin")
        assert memories[0].content == "林喜欢喝美式咖啡"
        # 角色数据不丢
        assert upgraded.characters.get("char-lin") is not None
        # 新表已就位且可用
        tables = {
            row[0]
            for row in upgraded.connections.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {
            "relationships", "character_model_bindings",
            "journals", "sim_clock", "sim_events",
        } <= tables
    finally:
        upgraded.close()


def test_v1_library_upgrades_to_v4(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "legacy-v1.db"
    original = list(migrations_module.MIGRATIONS)

    monkeypatch.setattr(migrations_module, "MIGRATIONS", original[:1])
    legacy = Database(str(db_path))
    assert legacy.version() == 1
    legacy.characters.save(Character(id="c1", name="旧角色"))
    legacy.close()

    monkeypatch.setattr(migrations_module, "MIGRATIONS", original)
    upgraded = Database(str(db_path))
    try:
        assert upgraded.version() == CURRENT_VERSION
        assert upgraded.characters.get("c1") is not None
    finally:
        upgraded.close()


def test_repeated_migrate_does_not_change_schema(db: Database) -> None:
    before = _schema_snapshot(db)
    assert db.migrate() == CURRENT_VERSION
    assert db.migrate() == CURRENT_VERSION
    assert _schema_snapshot(db) == before


def test_repeated_open_keeps_schema_and_data(tmp_path, db: Database) -> None:
    db.characters.save(Character(id="c1", name="老角色"))
    db.memories.add(Memory(id="m1", character_id="c1", content="记忆内容"))
    before = _schema_snapshot(db)

    again = Database(str(tmp_path / "nexus.db"))
    try:
        assert again.version() == CURRENT_VERSION
        assert _schema_snapshot(again) == before
        assert again.memories.count("c1") == 1
    finally:
        again.close()


def test_migration_version_table_has_no_duplicates(db: Database) -> None:
    conn = sqlite3.connect(str(db.connections._path))
    try:
        versions = [row[0] for row in conn.execute("SELECT version FROM schema_migrations")]
    finally:
        conn.close()
    assert sorted(versions) == list(range(1, CURRENT_VERSION + 1))
    assert len(versions) == len(set(versions))


def test_drift_repair_adds_missing_columns(tmp_path) -> None:
    """老库缺列时，v5 迁移要把它补上（关系与绑定不能静默失效）。"""
    db_path = tmp_path / "drifted.db"
    conn = sqlite3.connect(str(db_path))
    try:
        # 造一个"缺列"的老库：只有 v1~v3 的结构
        conn.executescript(
            "CREATE TABLE characters (id TEXT PRIMARY KEY, name TEXT NOT NULL,"
            " persona TEXT DEFAULT '', greeting TEXT DEFAULT '',"
            " tags_json TEXT DEFAULT '[]', avatar_color TEXT DEFAULT '',"
            " model_id TEXT DEFAULT '', created_at TEXT DEFAULT '',"
            " updated_at TEXT DEFAULT '', is_deleted INTEGER DEFAULT 0);"
            "CREATE TABLE relationships (id TEXT PRIMARY KEY,"
            " from_character_id TEXT, to_character_id TEXT, affinity REAL DEFAULT 0,"
            " trust REAL DEFAULT 0.5, stage TEXT DEFAULT 'stranger',"
            " last_interaction_at TEXT DEFAULT '', created_at TEXT DEFAULT '',"
            " updated_at TEXT DEFAULT '');"
            "CREATE TABLE character_model_bindings (character_id TEXT PRIMARY KEY,"
            " provider_id TEXT DEFAULT '', model_id TEXT DEFAULT '',"
            " temperature REAL DEFAULT 0.7, max_tokens INTEGER DEFAULT 2048,"
            " updated_at TEXT DEFAULT '');"
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
            " name TEXT NOT NULL, applied_at TEXT NOT NULL);"
            "INSERT INTO schema_migrations (version, name, applied_at)"
            " VALUES (1, 'initial', 'x'), (2, 'memory', 'x'), (3, 'rel', 'x');"
        )
        conn.commit()
    finally:
        conn.close()

    db = Database(str(db_path))
    try:
        assert db.version() == CURRENT_VERSION
        with db.connections.read() as c:
            rel_cols = {row[1] for row in c.execute("PRAGMA table_info(relationships)")}
            bind_cols = {
                row[1] for row in c.execute("PRAGMA table_info(character_model_bindings)")
            }
        assert "interactions" in rel_cols and "note" in rel_cols
        assert "source" in bind_cols
    finally:
        db.close()
