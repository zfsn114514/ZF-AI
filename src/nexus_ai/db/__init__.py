"""ZF AI 持久层门面。

用法::

    from nexus_ai.db import Database

    db = Database("data/nexus.db")          # 初始化 + 迁移（幂等）
    with db.transaction():                   # 原子边界：保存角色 + 开场白
        saved = db.characters.save(character)
        db.messages.append(saved.id, greeting_message)

    db.characters.list()                     # 排除软删角色
    db.messages.list_by_character(cid, limit=50, offset=0)
    db.settings.set("theme", {"mode": "dark"})
"""
from __future__ import annotations

from pathlib import Path

from .connection import ConnectionManager
from .migrations import MigrationRunner
from .repositories import (
    InMemoryGroupChatRepository,
    SQLiteCharacterRepository,
    SQLiteGroupChatRepository,
    SQLiteJournalRepository,
    SQLiteMemoryRepository,
    SQLiteMessageRepository,
    SQLiteModelBindingRepository,
    SQLiteProviderRepository,
    SQLiteRelationshipRepository,
    SQLiteSettingsRepository,
    SQLiteSimClockRepository,
    utc_now_iso,
)

__all__ = [
    "Database",
    "ConnectionManager",
    "MigrationRunner",
    "InMemoryGroupChatRepository",
    "SQLiteCharacterRepository",
    "SQLiteGroupChatRepository",
    "SQLiteJournalRepository",
    "SQLiteMemoryRepository",
    "SQLiteMessageRepository",
    "SQLiteModelBindingRepository",
    "SQLiteProviderRepository",
    "SQLiteRelationshipRepository",
    "SQLiteSettingsRepository",
    "SQLiteSimClockRepository",
    "utc_now_iso",
]


class Database:
    """持久层门面：初始化、迁移、事务与全部仓库。

    线程模型：每线程独立连接（见 connection.py 模块文档）。Repository
    方法可在任意线程直接调用——UI/Provider 回调线程无需额外同步。
    """

    def __init__(
        self, db_path: str | Path, *, busy_timeout_ms: int = 10_000
    ) -> None:
        self.connections = ConnectionManager(db_path, busy_timeout_ms=busy_timeout_ms)
        self._runner = MigrationRunner(self.connections)
        # 首次使用即完成建表/迁移；对已迁移库幂等，绝不删除或重建数据库
        self._runner.migrate()

        self.characters = SQLiteCharacterRepository(self.connections)
        self.messages = SQLiteMessageRepository(self.connections)
        self.providers = SQLiteProviderRepository(self.connections)
        self.settings = SQLiteSettingsRepository(self.connections)
        self.memories = SQLiteMemoryRepository(self.connections)
        # V0.2 新增四组业务表
        self.relationships = SQLiteRelationshipRepository(self.connections)
        self.bindings = SQLiteModelBindingRepository(self.connections)
        self.journals = SQLiteJournalRepository(self.connections)
        self.sim_clock = SQLiteSimClockRepository(self.connections)
        # 群聊：群档案 + 群消息（与单角色对话同库、同连接池）
        self.groups = SQLiteGroupChatRepository(self.connections)

    # ------------------------------------------------------------------

    def migrate(self) -> int:
        """应用全部待执行迁移并返回当前版本号；重复调用幂等。"""
        return self._runner.migrate()

    def version(self) -> int:
        """当前 schema_migrations 版本。"""
        return self._runner.current_version()

    def transaction(self):
        """显式事务上下文。

        块内的全部 Repository 写入共用同一事务：正常退出统一提交，
        异常统一回滚——保证「一次保存角色 + 开场白消息」这类跨表
        操作的原子性。
        """
        return self.connections.transaction()

    def close(self) -> None:
        """关闭当前线程的连接；其他线程的连接随线程结束自动回收。"""
        self.connections.close()

