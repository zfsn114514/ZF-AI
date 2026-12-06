"""schema_migrations 版本化迁移机制。

设计要点
--------
* ``schema_migrations`` 表记录已应用的迁移版本（主键即版本号），
  ``current_version`` 取 ``MAX(version)``。
* 每个迁移在一个 ``BEGIN IMMEDIATE`` 事务内执行：DDL 语句逐条执行
  （避免 ``executescript`` 隐式 COMMIT 破坏原子性），版本记录与
  结构变更同事务提交——失败即整体回滚，不会留下半迁移状态。
* ``migrate()`` 只应用 ``version > current`` 的迁移，重复执行是
  幂等的：已迁移过的库再次 ``migrate()`` 不会改动任何结构或数据。
* 新迁移：在 ``MIGRATIONS`` 列表末尾追加版本号递增的 Migration，
  禁止修改已发布的迁移脚本内容。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .connection import ConnectionManager

__all__ = ["Migration", "MigrationRunner", "MIGRATIONS"]


@dataclass(frozen=True)
class Migration:
    """一次迁移。

    Attributes:
        version: 版本号（递增）。
        name: 迁移名（写进 ``schema_migrations``）。
        sql: 要执行的 SQL 脚本（按语句拆分逐条执行）。
        apply_fn: 可选的 Python 步骤，在同一事务里执行。
            用于**幂等修复**这类 SQL 表达不了的迁移
            （例如"列不存在才补列"——``ALTER TABLE ADD COLUMN`` 遇重复列会报错）。
    """

    version: int
    name: str
    sql: str = ""
    apply_fn: Callable[[sqlite3.Connection], None] | None = None


def _load_v1_sql() -> str:
    return (Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8")


def _load_v2_sql() -> str:
    return (Path(__file__).with_name("schema_memory.sql")).read_text(encoding="utf-8")


def _load_v3_sql() -> str:
    return (Path(__file__).with_name("schema_relationship.sql")).read_text(encoding="utf-8")


def _load_v4_sql() -> str:
    return (Path(__file__).with_name("schema_life.sql")).read_text(encoding="utf-8")


def _load_v9_sql() -> str:
    return (Path(__file__).with_name("schema_group.sql")).read_text(encoding="utf-8")


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """取表当前的列名集合（表不存在时返回空集）。

    ``PRAGMA table_info(...)`` 不支持绑定参数，表名只能拼进语句——
    调用方只传本模块常量清单里的表名（非用户输入），因此没有注入面。
    """
    try:
        rows = conn.execute("PRAGMA table_info(" + table + ")").fetchall()
    except sqlite3.Error:
        return set()
    return {str(row[1]) for row in rows}


#: 漂移修复清单：``(表名, 缺列名, 完整 ALTER 语句)``
#: 语句写死，不做任何字符串拼接（表名/列名均为本模块常量）。
_COLUMN_REPAIRS: tuple[tuple[str, str, str], ...] = (
    ("memories", "source_message_id", "ALTER TABLE memories ADD COLUMN source_message_id TEXT"),
    ("memories", "source_offset", "ALTER TABLE memories ADD COLUMN source_offset INTEGER"),
    (
        "relationships",
        "interactions",
        "ALTER TABLE relationships ADD COLUMN interactions INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "relationships",
        "note",
        "ALTER TABLE relationships ADD COLUMN note TEXT NOT NULL DEFAULT ''",
    ),
    (
        "characters",
        "voice_name",
        "ALTER TABLE characters ADD COLUMN voice_name TEXT NOT NULL DEFAULT ''",
    ),
    (
        "characters",
        "avatar_path",
        "ALTER TABLE characters ADD COLUMN avatar_path TEXT NOT NULL DEFAULT ''",
    ),
    (
        "characters",
        "voice_rate",
        "ALTER TABLE characters ADD COLUMN voice_rate INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "characters",
        "voice_volume",
        "ALTER TABLE characters ADD COLUMN voice_volume INTEGER NOT NULL DEFAULT 80",
    ),
    (
        "character_model_bindings",
        "source",
        "ALTER TABLE character_model_bindings "
        "ADD COLUMN source TEXT NOT NULL DEFAULT 'binding'",
    ),
)


def _repair_schema_drift(conn: sqlite3.Connection) -> None:
    """补齐历史库里**缺失的列**（schema 漂移修复）。

    背景：v3/v4 的 schema 文件在迁移发布后又被追加过列
    （``relationships.interactions`` / ``relationships.note`` /
    ``character_model_bindings.source``），而这些迁移在旧库里**早已被
    标记为已应用**——于是旧库永远补不上这些列，
    写关系数据时直接 ``no column named interactions``，
    关系演进与模型绑定静默失效。

    做法：列不存在才补（``ALTER TABLE ADD COLUMN`` 遇重复列会直接报错，
    所以必须先查 ``PRAGMA table_info``）——新库、老库都幂等。

    补列语句是**写死的完整 SQL**（表名/列名都是常量，不做任何拼接），
    因此不存在注入面，也不需要 f-string。
    """
    for table, column, statement in _COLUMN_REPAIRS:
        existing = _table_columns(conn, table)
        if not existing:
            continue  # 表不存在（例如只跑了部分迁移）——交给对应迁移建表
        if column in existing:
            continue
        conn.execute(statement)


MIGRATIONS: list[Migration] = [
    Migration(version=1, name="initial schema", sql=_load_v1_sql()),
    # v2：长期记忆表。纯追加（新表 + 新索引），对既有数据零影响，
    # 老库升级与新库初始化走同一条路径，均由 migrate() 幂等处理。
    Migration(version=2, name="long-term memory", sql=_load_v2_sql()),
    # v3：角色关系（有方向，A→B 与 B→A 相互独立）与角色→模型绑定。
    # 纯追加：新表 + 新索引；to_character_id 故意不加外键（可为用户哨兵）。
    Migration(version=3, name="relationships and model bindings", sql=_load_v3_sql()),
    # v4：角色生活——日记、虚拟时钟、生活事件流。纯追加：新表 + 新索引。
    Migration(version=4, name="life simulation: journals, clock, events", sql=_load_v4_sql()),
    # v5：修复 schema 漂移——给已存在的旧库补齐 v3/v4 之后才追加的列。
    # 纯 Python 步骤（"列不存在才补"无法用 SQL 幂等表达）。
    Migration(
        version=5,
        name="repair drifted columns (interactions, note, binding source)",
        sql="",
        apply_fn=_repair_schema_drift,
    ),
    # v6：角色语音设置（音色 / 语速 / 音量）。
    # 老库跑不到 v1 的 schema.sql，必须在这里补列（同样"列不存在才补"）。
    Migration(
        version=6,
        name="character voice settings (voice_name, voice_rate, voice_volume)",
        sql="",
        apply_fn=_repair_schema_drift,
    ),
    Migration(
        version=7,
        name="character avatar image path",
        sql="",
        apply_fn=_repair_schema_drift,
    ),
    Migration(8, "memory utterance provenance", "", apply_fn=_repair_schema_drift),
    # v9：群聊（群档案 + 群消息）。纯追加：新表 + 新索引，旧库升级零影响。
    Migration(version=9, name="group chat", sql=_load_v9_sql()),
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def split_sql_statements(script: str) -> list[str]:
    """把 SQL 脚本拆成可单独 execute 的语句。

    仅用于本包自带的受控脚本：正确跳过 ``--`` 行注释、``/* */`` 块注释
    与单引号字符串字面量（含 ``''`` 转义），不依赖脆弱的纯分号切分。
    """
    statements: list[str] = []
    buf: list[str] = []
    in_string = False
    i, n = 0, len(script)
    while i < n:
        ch = script[i]
        if not in_string and script.startswith("--", i):
            j = script.find("\n", i)
            i = n if j == -1 else j + 1
            continue
        if not in_string and script.startswith("/*", i):
            j = script.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        if ch == "'":
            in_string = not in_string
            buf.append(ch)
            i += 1
            continue
        if ch == ";" and not in_string:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


_SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""


class MigrationRunner:
    """基于 ConnectionManager 的迁移执行器。"""

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def _ensure_table(self, conn: sqlite3.Connection) -> None:
        conn.execute(_SCHEMA_MIGRATIONS_DDL)

    def current_version(self) -> int:
        """返回已应用的最高迁移版本（空库为 0）。"""
        with self._manager.read() as conn:
            self._ensure_table(conn)
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
            ).fetchone()
            assert row is not None
            return int(row[0])

    def migrate(self) -> int:
        """应用全部待执行迁移，返回迁移后的版本号。幂等，可重复调用。"""
        with self._manager.write() as conn:
            self._ensure_table(conn)
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
            ).fetchone()
            current = int(row[0]) if row is not None else 0
            for migration in MIGRATIONS:
                if migration.version <= current:
                    continue
                for statement in split_sql_statements(migration.sql):
                    conn.execute(statement)
                if migration.apply_fn is not None:
                    migration.apply_fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) "
                    "VALUES (?, ?, ?)",
                    (migration.version, migration.name, _utc_now_iso()),
                )
        return self.current_version()
