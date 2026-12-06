"""Repository 协议（供 Agent 03/04/05/07 面向协议编程）与 SQLite 实现。

协作约定：先交付协议，再交付实现。任何满足同一协议的内存实现都
可与 SQLite 实现互换。

设计要点
--------
* 协议用 ``typing.Protocol`` 定义，供依赖方 ``isinstance``/静态检查；
  SQLite 实现只依赖 :class:`~nexus_ai.db.connection.ConnectionManager`
  的 ``read()/write()`` 上下文，天然与事务边界解耦。
* 所有 SQL 全部参数化（占位符 ``?``），不存在字符串拼接 SQL，无注入面。
* 时间戳统一 ISO 8601 UTC（含 ``+00:00`` 偏移），字典序即时间序。
* characters 为软删除：``delete()`` 置 ``is_deleted=1``，``list()/get()``
  永远排除已软删行；``save()`` 的 upsert 不改动 ``is_deleted`` 标志。
* ChatMessage 的 ``streaming/timestamp/error`` 存入 ``metadata_json``，
  读取时完整还原，保证 round-trip 无损。
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Protocol, runtime_checkable

from .connection import ConnectionManager
from .types import (
    Character,
    ChatMessage,
    JournalEntry,
    Memory,
    ModelBinding,
    ProviderConfig,
    Relationship,
    SimClock,
    SimEvent,
)

__all__ = [
    "CharacterRepositoryProtocol",
    "MessageRepositoryProtocol",
    "ProviderRepositoryProtocol",
    "SettingsRepositoryProtocol",
    "MemoryRepositoryProtocol",
    "RelationshipRepository",
    "RelationshipRepositoryProtocol",
    "ModelBindingRepository",
    "JournalRepository",
    "SimClockRepository",
    "SQLiteCharacterRepository",
    "SQLiteMessageRepository",
    "SQLiteProviderRepository",
    "SQLiteSettingsRepository",
    "SQLiteMemoryRepository",
    "SQLiteRelationshipRepository",
    "SQLiteModelBindingRepository",
    "SQLiteJournalRepository",
    "SQLiteSimClockRepository",
    "SQLiteGroupChatRepository",
    "InMemoryGroupChatRepository",
]


def utc_now_iso() -> str:
    """ISO 8601 UTC 时间戳，例如 2026-11-20T15:44:49.123456+00:00。"""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _new_id() -> str:
    return uuid.uuid4().hex


# ---------------------------------------------------------------------------
# 模型字段适配
# ---------------------------------------------------------------------------
# core.models 是业务层唯一数据源，其字段名与数据库列名存在少量既定差异
# （例如 Relationship.last_interaction ↔ 列 last_interaction_at、
# SimEvent.event_at ↔ 列 at）。差异集中在本表收敛：仓储代码只说列名，
# 由适配层翻译成模型实际拥有的字段名。
# 若 core 将来补齐更多字段，适配层会自动带上，无需改动仓储。

#: (模型类名, DB 列名) → 模型属性候选名（按优先级）
_FIELD_ALIASES: dict[tuple[str, str], tuple[str, ...]] = {
    ("Relationship", "last_interaction_at"): ("last_interaction", "last_interaction_at"),
    ("SimEvent", "at"): ("event_at", "at"),
}


def _model_field_names(model_cls: type) -> set[str]:
    return {f.name for f in dataclasses.fields(model_cls)}


def _build_model(model_cls: type, values: dict):
    """按模型实际字段过滤并构造对象（模型没有的 DB 列被忽略）。"""
    names = _model_field_names(model_cls)
    kwargs: dict[str, object] = {}
    for key, value in values.items():
        if key in names:
            kwargs[key] = value
            continue
        for alias in _FIELD_ALIASES.get((model_cls.__name__, key), ()):
            if alias in names:
                kwargs[alias] = value
                break
    return model_cls(**kwargs)


def _read_model_field(model, db_column: str, default=None):
    """从模型对象读取与 DB 列对应的值（按别名表回退）。"""
    candidates = _FIELD_ALIASES.get((type(model).__name__, db_column), (db_column,))
    for name in candidates:
        if hasattr(model, name):
            value = getattr(model, name)
            if value is not None:
                return value
    return default


# ---------------------------------------------------------------------------
# 协议（唯一事实源：Agent 03/04/05/07 面向这些协议编程）
# ---------------------------------------------------------------------------


@runtime_checkable
class CharacterRepositoryProtocol(Protocol):
    """角色档案仓库。delete 为软删除。"""

    def list(self) -> list[Character]: ...
    def get(self, character_id: str) -> Character | None: ...
    def save(self, character: Character) -> Character: ...
    def delete(self, character_id: str) -> None: ...


@runtime_checkable
class MessageRepositoryProtocol(Protocol):
    """聊天消息仓库。分页按 (created_at, id) 升序，越新越靠后。"""

    def append(self, character_id: str, message: ChatMessage) -> ChatMessage: ...
    def append_batch(
        self, character_id: str, messages: list[ChatMessage]
    ) -> list[ChatMessage]: ...
    def list_by_character(
        self, character_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[ChatMessage]: ...
    def count(self, character_id: str) -> int: ...


@runtime_checkable
class ProviderRepositoryProtocol(Protocol):
    """模型 Provider 仓库。"""

    def list(self) -> list[ProviderConfig]: ...
    def get(self, provider_id: str) -> ProviderConfig | None: ...
    def save(self, config: ProviderConfig) -> ProviderConfig: ...
    def delete(self, provider_id: str) -> None: ...


@runtime_checkable
class SettingsRepositoryProtocol(Protocol):
    """键值设置仓库（JSON 序列化存储）。"""

    def get(self, key: str, default: object = None) -> object: ...
    def set(self, key: str, value: object) -> None: ...


# ---------------------------------------------------------------------------
# V0.2 协议（关系 / 模型绑定 / 日记 / 虚拟时钟）
# ---------------------------------------------------------------------------


@runtime_checkable
class RelationshipRepository(Protocol):
    """角色关系仓库（**下游接口契约，签名不可更改**）。

    关系是有方向的：``get(from, to)`` 取的是 from 视角的关系，
    ``list_from`` 列出该角色主动发起的全部关系，``list_to`` 列出
    指向该角色的全部关系（含指向用户哨兵 "__user__" 的记录）。
    同一 (from, to) 方向至多一条记录，由数据库唯一约束保证。
    """

    def get(self, from_character_id: str, to_character_id: str) -> Relationship | None: ...
    def list_from(self, character_id: str) -> list[Relationship]: ...
    def list_to(self, character_id: str) -> list[Relationship]: ...
    def upsert(self, rel: Relationship) -> Relationship: ...
    def delete(self, relationship_id: str) -> None: ...


#: 与既有 ``*RepositoryProtocol`` 命名保持一致的别名
RelationshipRepositoryProtocol = RelationshipRepository


@runtime_checkable
class ModelBindingRepository(Protocol):
    """角色 → 模型绑定仓库：一个角色至多一条绑定。"""

    def get(self, character_id: str) -> ModelBinding | None: ...
    def upsert(self, binding: ModelBinding) -> ModelBinding: ...
    def delete(self, character_id: str) -> None: ...


@runtime_checkable
class JournalRepository(Protocol):
    """角色日记仓库。delete 为软删除。"""

    def list(self, character_id: str, limit: int = 50) -> list[JournalEntry]: ...
    def get(self, entry_id: str) -> JournalEntry | None: ...
    def add(self, entry: JournalEntry) -> JournalEntry: ...
    def update(self, entry_id: str, changes: dict) -> JournalEntry | None: ...
    def delete(self, entry_id: str) -> None: ...


@runtime_checkable
class SimClockRepository(Protocol):
    """虚拟时钟与生活事件流仓库。"""

    def get(self, character_id: str) -> SimClock | None: ...
    def upsert(self, clock: SimClock) -> SimClock: ...
    def append_event(self, event: SimEvent) -> SimEvent: ...
    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]: ...


# ---------------------------------------------------------------------------
# 内部映射工具
# ---------------------------------------------------------------------------


def _row_opt(row: sqlite3.Row, key: str, default):
    """读取可能不存在的列（老库尚未迁移时返回默认值）。"""
    try:
        value = row[key]
    except (IndexError, KeyError):
        return default
    return default if value is None else value


def _row_to_character(row: sqlite3.Row) -> Character:
    return Character(
        id=row["id"],
        name=row["name"],
        persona=row["persona"],
        greeting=row["greeting"],
        tags=list(json.loads(row["tags_json"])),
        avatar_color=row["avatar_color"],
        avatar_path=_row_opt(row, "avatar_path", ""),
        model_id=row["model_id"],
        voice_name=_row_opt(row, "voice_name", ""),
        voice_rate=int(_row_opt(row, "voice_rate", 0) or 0),
        voice_volume=int(_row_opt(row, "voice_volume", 80) or 80),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_message(row: sqlite3.Row) -> ChatMessage:
    metadata = json.loads(row["metadata_json"])
    return ChatMessage(
        id=row["id"],
        role=row["role"],  # type: ignore[arg-type]
        content=row["content"],
        streaming=bool(metadata.get("streaming", False)),
        timestamp=str(metadata.get("display_ts", "")),
        error=str(metadata.get("error", "")),
        attachments=list(metadata.get("attachments") or []),
        thinking=str(metadata.get("thinking", "") or ""),
    )


def _message_metadata(message: ChatMessage) -> str:
    metadata: dict[str, object] = {}
    if message.streaming:
        metadata["streaming"] = True
    if message.timestamp:
        metadata["display_ts"] = message.timestamp
    if message.error:
        metadata["error"] = message.error
    if message.thinking:
        metadata["thinking"] = message.thinking
    if message.attachments:
        # 图片本体存在缓存目录里，库里只留描述符（否则历史记录会被 base64 撑爆）
        metadata["attachments"] = list(message.attachments)
    return json.dumps(metadata, ensure_ascii=False)


def _row_to_provider(row: sqlite3.Row) -> ProviderConfig:
    return ProviderConfig(
        id=row["id"],
        name=row["name"],
        provider_type=row["provider_type"],
        base_url=row["base_url"],
        api_key=row["api_key"],
        model_id=row["model_id"],
        enabled=bool(row["enabled"]),
    )


def _row_to_relationship(row: sqlite3.Row) -> Relationship:
    return _build_model(
        Relationship,
        {
            "id": row["id"],
            "from_character_id": row["from_character_id"],
            "to_character_id": row["to_character_id"],
            "affinity": float(row["affinity"]),
            "trust": float(row["trust"]),
            "stage": row["stage"],
            "last_interaction_at": row["last_interaction_at"],
            "interactions": int(row["interactions"]),
            "note": row["note"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        },
    )


def _row_to_model_binding(row: sqlite3.Row) -> ModelBinding:
    return _build_model(
        ModelBinding,
        {
            "character_id": row["character_id"],
            "provider_id": row["provider_id"],
            "model_id": row["model_id"],
            "temperature": float(row["temperature"]),
            "max_tokens": int(row["max_tokens"]),
            "source": row["source"],
            "updated_at": row["updated_at"],
        },
    )


def _row_to_journal(row: sqlite3.Row) -> JournalEntry:
    return _build_model(
        JournalEntry,
        {
            "id": row["id"],
            "character_id": row["character_id"],
            "entry_date": row["entry_date"],
            "content": row["content"],
            "mood": row["mood"],
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        },
    )


def _row_to_sim_clock(row: sqlite3.Row) -> SimClock:
    return SimClock(
        character_id=row["character_id"],
        virtual_now=row["virtual_now"],
        last_real_time=row["last_real_time"],
        speed=float(row["speed"]),
        updated_at=row["updated_at"],
    )


def _row_to_sim_event(row: sqlite3.Row) -> SimEvent:
    return _build_model(
        SimEvent,
        {
            "id": row["id"],
            "character_id": row["character_id"],
            "at": row["at"],
            "kind": row["kind"],
            "summary": row["summary"],
            "created_at": row["created_at"],
        },
    )


# ---------------------------------------------------------------------------
# SQLite 实现
# ---------------------------------------------------------------------------


class SQLiteCharacterRepository:
    """角色仓库：upsert 保存、软删除、列表永远排除已删行。"""

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def list(self) -> list[Character]:
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM characters WHERE is_deleted = 0 ORDER BY updated_at DESC"
            ).fetchall()
        return [_row_to_character(row) for row in rows]

    def get(self, character_id: str) -> Character | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE id = ? AND is_deleted = 0",
                (character_id,),
            ).fetchone()
        return _row_to_character(row) if row is not None else None

    def save(self, character: Character) -> Character:
        """upsert 保存并返回带权威时间戳的角色。

        新建时若未提供 created_at/updated_at 则取当前 UTC 时间；
        更新时保留原 created_at、刷新 updated_at；不改动 is_deleted。
        """
        now = utc_now_iso()
        with self._manager.write() as conn:
            existing = conn.execute(
                "SELECT created_at FROM characters WHERE id = ?", (character.id,)
            ).fetchone()
            created_at = (
                str(existing["created_at"]) if existing is not None
                else character.created_at or now
            )
            conn.execute(
                "INSERT INTO characters "
                "(id, name, persona, greeting, tags_json, avatar_color, avatar_path, model_id, "
                " voice_name, voice_rate, voice_volume, "
                " created_at, updated_at, is_deleted) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0) "
                "ON CONFLICT(id) DO UPDATE SET "
                "  name = excluded.name, persona = excluded.persona, "
                "  greeting = excluded.greeting, tags_json = excluded.tags_json, "
                "  avatar_color = excluded.avatar_color, model_id = excluded.model_id, "
                "  avatar_path = excluded.avatar_path, "
                "  voice_name = excluded.voice_name, "
                "  voice_rate = excluded.voice_rate, "
                "  voice_volume = excluded.voice_volume, "
                "  updated_at = excluded.updated_at",
                (
                    character.id,
                    character.name,
                    character.persona,
                    character.greeting,
                    json.dumps(character.tags, ensure_ascii=False),
                    character.avatar_color,
                    character.avatar_path,
                    character.model_id,
                    character.voice_name,
                    int(character.voice_rate),
                    int(character.voice_volume),
                    created_at,
                    now,
                ),
            )
        return self._read_any(character.id)

    def delete(self, character_id: str) -> None:
        """软删除：置 is_deleted=1；重复删除幂等；角色不存在时静默。"""
        with self._manager.write() as conn:
            conn.execute(
                "UPDATE characters SET is_deleted = 1, updated_at = ? "
                "WHERE id = ? AND is_deleted = 0",
                (utc_now_iso(), character_id),
            )

    def _read_any(self, character_id: str) -> Character:
        """按 id 读取（含已软删行），供 save 返回权威数据。"""
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE id = ?", (character_id,)
            ).fetchone()
        assert row is not None  # 刚刚 upsert 过，必然存在
        return _row_to_character(row)


class SQLiteMessageRepository:
    """消息仓库：追加、批量追加、按角色分页读取。"""

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def append(self, character_id: str, message: ChatMessage) -> ChatMessage:
        stored = self.append_batch(character_id, [message])
        return stored[0]

    def append_batch(
        self, character_id: str, messages: list[ChatMessage]
    ) -> list[ChatMessage]:
        """批量追加；单次事务完成，角色不存在时整体失败（外键约束）。

        同一批内时间戳按插入顺序微秒级递增，保证 (created_at, id)
        排序即为插入顺序。
        """
        if not messages:
            return []
        base = datetime.now(timezone.utc)
        rows: list[tuple[str, str, str, str, str]] = []
        stored: list[ChatMessage] = []
        for index, message in enumerate(messages):
            message_id = message.id or _new_id()
            created_at = (base + timedelta(microseconds=index)).isoformat(
                timespec="microseconds"
            )
            rows.append(
                (
                    message_id,
                    character_id,
                    message.role,
                    message.content,
                    created_at,
                    _message_metadata(message),
                )
            )
            stored.append(
                ChatMessage(
                    id=message_id,
                    role=message.role,
                    content=message.content,
                    streaming=message.streaming,
                    timestamp=message.timestamp,
                    error=message.error,
                    attachments=list(message.attachments or []),
                    thinking=message.thinking,
                )
            )
        with self._manager.write() as conn:
            conn.executemany(
                "INSERT INTO chat_messages "
                "(id, character_id, role, content, created_at, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )
        return stored

    def list_by_character(
        self, character_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[ChatMessage]:
        """按 (created_at, id) 升序分页读取；limit/offset 必须非负。"""
        if limit < 0 or offset < 0:
            raise ValueError("limit/offset 必须非负")
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE character_id = ? "
                "ORDER BY created_at, id LIMIT ? OFFSET ?",
                (character_id, limit, offset),
            ).fetchall()
        return [_row_to_message(row) for row in rows]

    def count(self, character_id: str) -> int:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM chat_messages WHERE character_id = ?",
                (character_id,),
            ).fetchone()
        assert row is not None
        return int(row["n"])

    def delete_for_character(self, character_id: str) -> None:
        """清空指定角色的全部消息（支撑 ChatService.clear_history）。"""
        with self._manager.write() as conn:
            conn.execute(
                "DELETE FROM chat_messages WHERE character_id = ?", (character_id,)
            )


class SQLiteProviderRepository:
    """Provider 仓库：硬删除（配置可随时重建，无需软删）。"""

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def list(self) -> list[ProviderConfig]:
        with self._manager.read() as conn:
            rows = conn.execute("SELECT * FROM providers ORDER BY name").fetchall()
        return [_row_to_provider(row) for row in rows]

    def get(self, provider_id: str) -> ProviderConfig | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM providers WHERE id = ?", (provider_id,)
            ).fetchone()
        return _row_to_provider(row) if row is not None else None

    def save(self, config: ProviderConfig) -> ProviderConfig:
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO providers "
                "(id, name, provider_type, base_url, api_key, model_id, enabled) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "  name = excluded.name, provider_type = excluded.provider_type, "
                "  base_url = excluded.base_url, api_key = excluded.api_key, "
                "  model_id = excluded.model_id, enabled = excluded.enabled",
                (
                    config.id,
                    config.name,
                    config.provider_type,
                    config.base_url,
                    config.api_key,
                    config.model_id,
                    1 if config.enabled else 0,
                ),
            )
        return config

    def delete(self, provider_id: str) -> None:
        with self._manager.write() as conn:
            conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))


class SQLiteSettingsRepository:
    """键值设置仓库：value 以 JSON 序列化存储。"""

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def get(self, key: str, default: object = None) -> object:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT value_json FROM settings_kv WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        return json.loads(str(row["value_json"]))

    def set(self, key: str, value: object) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO settings_kv (key, value_json) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                (key, payload),
            )


# ---------------------------------------------------------------------------
# 长期记忆（v2 迁移新增，见 schema_memory.sql）
# ---------------------------------------------------------------------------


@runtime_checkable
class MemoryRepositoryProtocol(Protocol):
    """长期记忆仓库。delete 为软删除，记忆可恢复。"""

    def list(self, character_id: str, kind: str | None = None) -> list[Memory]: ...
    def get(self, memory_id: str) -> Memory | None: ...
    def add(self, memory: Memory) -> Memory: ...
    def update(self, memory_id: str, changes: dict) -> Memory | None: ...
    def delete(self, memory_id: str) -> None: ...
    def search(self, character_id: str, keyword: str, limit: int = 50) -> list[Memory]: ...
    def count(self, character_id: str) -> int: ...
    def count_by_kind(self, character_id: str) -> dict[str, int]: ...


def _row_to_memory(row: sqlite3.Row) -> Memory:
    return Memory(
        id=str(row["id"]),
        character_id=str(row["character_id"]),
        content=str(row["content"]),
        kind=str(row["kind"]),
        importance=float(row["importance"]),
        source=str(row["source"]),
        source_message_id=row["source_message_id"],
        source_offset=row["source_offset"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class SQLiteMemoryRepository:
    """记忆仓库：按角色隔离、软删除、重要性排序。

    排序规则固定为 ``importance DESC, created_at DESC, id DESC``——第三键
    保证同重要性同时间的记录顺序稳定，分页不会漂移。
    """

    #: 允许通过 update() 修改的列（白名单，防止调用方注入任意列名）
    _UPDATABLE = frozenset({"content", "kind", "importance", "last_accessed_at"})

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def list(self, character_id: str, kind: str | None = None) -> list[Memory]:
        sql = (
            "SELECT * FROM memories "
            "WHERE character_id = ? AND is_deleted = 0"
        )
        params: list[object] = [character_id]
        if kind is not None:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY importance DESC, created_at DESC, id DESC"
        with self._manager.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_memory(row) for row in rows]

    def get(self, memory_id: str) -> Memory | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE id = ? AND is_deleted = 0",
                (memory_id,),
            ).fetchone()
        return _row_to_memory(row) if row is not None else None

    def add(self, memory: Memory) -> Memory:
        now = utc_now_iso()
        memory_id = memory.id or _new_id()
        created_at = memory.created_at or now
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO memories "
                "(id, character_id, content, kind, importance, source, "
                " created_at, updated_at, last_accessed_at, is_deleted) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 0)",
                (
                    memory_id,
                    memory.character_id,
                    memory.content,
                    memory.kind,
                    float(memory.importance),
                    memory.source,
                    created_at,
                    now,
                ),
            )
            if memory.source_message_id:
                conn.execute("UPDATE memories SET source_message_id=?, source_offset=? WHERE id=?",
                             (memory.source_message_id, memory.source_offset, memory_id))
        return Memory(
            id=memory_id,
            character_id=memory.character_id,
            content=memory.content,
            kind=memory.kind,
            importance=float(memory.importance),
            source=memory.source,
            source_message_id=memory.source_message_id,
            source_offset=memory.source_offset,
            created_at=created_at,
            updated_at=now,
        )

    def source_utterance(self, memory: Memory) -> tuple[str, str] | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT msg.role, msg.content FROM memories m JOIN chat_messages msg "
                "ON msg.id = m.source_message_id AND msg.character_id = m.character_id "
                "WHERE m.id = ? AND m.character_id = ? AND m.source = 'extracted' AND m.is_deleted = 0",
                (memory.id, memory.character_id),
            ).fetchone()
        return (row[0], row[1]) if row else None

    def update(self, memory_id: str, changes: dict) -> Memory | None:
        """按白名单更新字段并返回更新后的记忆；不存在或已删返回 None。"""
        allowed = {k: v for k, v in changes.items() if k in self._UPDATABLE}
        if not allowed:
            return self.get(memory_id)
        assignments = ", ".join(f"{column} = ?" for column in allowed)
        with self._manager.write() as conn:
            cursor = conn.execute(
                f"UPDATE memories SET {assignments}, updated_at = ? "
                "WHERE id = ? AND is_deleted = 0",
                (*allowed.values(), utc_now_iso(), memory_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get(memory_id)

    def delete(self, memory_id: str) -> None:
        """软删除；已删除或不存在时静默返回（幂等）。"""
        with self._manager.write() as conn:
            conn.execute(
                "UPDATE memories SET is_deleted = 1, updated_at = ? WHERE id = ?",
                (utc_now_iso(), memory_id),
            )

    def search(
        self, character_id: str, keyword: str, limit: int = 50
    ) -> list[Memory]:
        """子串匹配（LIKE 转义 % _ \\），空关键词返回全部。"""
        if not keyword:
            return self.list(character_id)
        escaped = (
            keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM memories "
                "WHERE character_id = ? AND is_deleted = 0 "
                "  AND content LIKE ? ESCAPE '\\' "
                "ORDER BY importance DESC, created_at DESC, id DESC LIMIT ?",
                (character_id, f"%{escaped}%", int(limit)),
            ).fetchall()
        return [_row_to_memory(row) for row in rows]

    def count(self, character_id: str) -> int:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM memories "
                "WHERE character_id = ? AND is_deleted = 0",
                (character_id,),
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def count_by_kind(self, character_id: str) -> dict[str, int]:
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT kind, COUNT(*) AS n FROM memories "
                "WHERE character_id = ? AND is_deleted = 0 GROUP BY kind",
                (character_id,),
            ).fetchall()
        return {str(row["kind"]): int(row["n"]) for row in rows}


# ---------------------------------------------------------------------------
# V0.2 SQLite 实现：关系 / 模型绑定 / 日记 / 虚拟时钟
# ---------------------------------------------------------------------------


class SQLiteRelationshipRepository:
    """关系仓库：有方向、唯一约束、亲密度排序。

    * ``upsert`` 以 (from_character_id, to_character_id) 为冲突键——
      同一方向重复写入是"更新关系"而非"新建关系"，created_at 保留首次。
    * ``to_character_id`` 无外键，允许取用户哨兵 "__user__"。
    """

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def get(self, from_character_id: str, to_character_id: str) -> Relationship | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM relationships "
                "WHERE from_character_id = ? AND to_character_id = ?",
                (from_character_id, to_character_id),
            ).fetchone()
        return _row_to_relationship(row) if row is not None else None

    def list_from(self, character_id: str) -> list[Relationship]:
        """该角色主动发起的全部关系，按亲密度倒序。"""
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM relationships WHERE from_character_id = ? "
                "ORDER BY affinity DESC, updated_at DESC, id DESC",
                (character_id,),
            ).fetchall()
        return [_row_to_relationship(row) for row in rows]

    def list_to(self, character_id: str) -> list[Relationship]:
        """指向该角色的全部关系，按亲密度倒序。"""
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM relationships WHERE to_character_id = ? "
                "ORDER BY affinity DESC, updated_at DESC, id DESC",
                (character_id,),
            ).fetchall()
        return [_row_to_relationship(row) for row in rows]

    def upsert(self, rel: Relationship) -> Relationship:
        """按 (from, to) 写入或更新关系，返回落库后的权威对象。"""
        now = utc_now_iso()
        last_interaction = str(_read_model_field(rel, "last_interaction_at", "") or "")
        interactions = int(_read_model_field(rel, "interactions", 0) or 0)
        note = str(_read_model_field(rel, "note", "") or "")
        with self._manager.write() as conn:
            existing = conn.execute(
                "SELECT id, created_at FROM relationships "
                "WHERE from_character_id = ? AND to_character_id = ?",
                (rel.from_character_id, rel.to_character_id),
            ).fetchone()
            if existing is None:
                relationship_id = rel.id or _new_id()
                created_at = str(_read_model_field(rel, "created_at", "") or "") or now
                conn.execute(
                    "INSERT INTO relationships "
                    "(id, from_character_id, to_character_id, affinity, trust, stage, "
                    " last_interaction_at, interactions, note, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        relationship_id,
                        rel.from_character_id,
                        rel.to_character_id,
                        float(rel.affinity),
                        float(rel.trust),
                        rel.stage,
                        last_interaction,
                        interactions,
                        note,
                        created_at,
                        now,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE relationships SET affinity = ?, trust = ?, stage = ?, "
                    "last_interaction_at = ?, interactions = ?, note = ?, "
                    "updated_at = ? WHERE id = ?",
                    (
                        float(rel.affinity),
                        float(rel.trust),
                        rel.stage,
                        last_interaction,
                        interactions,
                        note,
                        now,
                        str(existing["id"]),
                    ),
                )
        stored = self.get(rel.from_character_id, rel.to_character_id)
        assert stored is not None  # 刚刚写入，必然存在
        return stored

    def delete(self, relationship_id: str) -> None:
        """删除关系（硬删除；不存在时静默，幂等）。"""
        with self._manager.write() as conn:
            conn.execute("DELETE FROM relationships WHERE id = ?", (relationship_id,))


class SQLiteModelBindingRepository:
    """模型绑定仓库：一个角色至多一条绑定，upsert 覆盖参数。"""

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def get(self, character_id: str) -> ModelBinding | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM character_model_bindings WHERE character_id = ?",
                (character_id,),
            ).fetchone()
        return _row_to_model_binding(row) if row is not None else None

    def upsert(self, binding: ModelBinding) -> ModelBinding:
        now = utc_now_iso()
        source = str(_read_model_field(binding, "source", "binding") or "binding")
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO character_model_bindings "
                "(character_id, provider_id, model_id, temperature, max_tokens, "
                " source, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(character_id) DO UPDATE SET "
                "  provider_id = excluded.provider_id, "
                "  model_id = excluded.model_id, "
                "  temperature = excluded.temperature, "
                "  max_tokens = excluded.max_tokens, "
                "  source = excluded.source, "
                "  updated_at = excluded.updated_at",
                (
                    binding.character_id,
                    binding.provider_id,
                    binding.model_id,
                    float(binding.temperature),
                    int(binding.max_tokens),
                    source,
                    now,
                ),
            )
        stored = self.get(binding.character_id)
        assert stored is not None  # 刚刚写入，必然存在
        return stored

    def delete(self, character_id: str) -> None:
        """删除绑定（硬删除；不存在时静默，幂等）。"""
        with self._manager.write() as conn:
            conn.execute(
                "DELETE FROM character_model_bindings WHERE character_id = ?",
                (character_id,),
            )


class SQLiteJournalRepository:
    """日记仓库：软删除、按本地日倒序、白名单更新。"""

    #: 允许通过 update() 修改的列（白名单，防止调用方注入任意列名）
    _UPDATABLE = frozenset({"entry_date", "content", "mood", "source"})

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def list(self, character_id: str, limit: int = 50) -> list[JournalEntry]:
        """列出该角色的有效日记，按 entry_date 倒序（最新在前）。"""
        if limit < 0:
            raise ValueError("limit 必须非负")
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM journals "
                "WHERE character_id = ? AND is_deleted = 0 "
                "ORDER BY entry_date DESC, created_at DESC, id DESC LIMIT ?",
                (character_id, int(limit)),
            ).fetchall()
        return [_row_to_journal(row) for row in rows]

    def get(self, entry_id: str) -> JournalEntry | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM journals WHERE id = ? AND is_deleted = 0",
                (entry_id,),
            ).fetchone()
        return _row_to_journal(row) if row is not None else None

    def add(self, entry: JournalEntry, *, source: str | None = None) -> JournalEntry:
        """新增日记。

        ``source``（auto/manual）可由关键字显式传入；core.models 的
        JournalEntry 若尚未带该字段，则默认写入 'auto'。
        """
        now = utc_now_iso()
        entry_id = entry.id or _new_id()
        created_at = str(_read_model_field(entry, "created_at", "") or "") or now
        entry_source = source or str(_read_model_field(entry, "source", "auto") or "auto")
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO journals "
                "(id, character_id, entry_date, content, mood, source, "
                " created_at, updated_at, is_deleted) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (
                    entry_id,
                    entry.character_id,
                    entry.entry_date,
                    entry.content,
                    entry.mood,
                    entry_source,
                    created_at,
                    now,
                ),
            )
        return _build_model(
            JournalEntry,
            {
                "id": entry_id,
                "character_id": entry.character_id,
                "entry_date": entry.entry_date,
                "content": entry.content,
                "mood": entry.mood,
                "source": entry_source,
                "created_at": created_at,
                "updated_at": now,
            },
        )

    def update(self, entry_id: str, changes: dict) -> JournalEntry | None:
        """按白名单更新字段并返回更新后的日记；不存在或已删返回 None。"""
        allowed = {k: v for k, v in changes.items() if k in self._UPDATABLE}
        if not allowed:
            return self.get(entry_id)
        assignments = ", ".join(f"{column} = ?" for column in allowed)
        with self._manager.write() as conn:
            cursor = conn.execute(
                f"UPDATE journals SET {assignments}, updated_at = ? "
                "WHERE id = ? AND is_deleted = 0",
                (*allowed.values(), utc_now_iso(), entry_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get(entry_id)

    def delete(self, entry_id: str) -> None:
        """软删除：置 is_deleted=1；已删除或不存在时静默返回（幂等）。"""
        with self._manager.write() as conn:
            conn.execute(
                "UPDATE journals SET is_deleted = 1, updated_at = ? WHERE id = ?",
                (utc_now_iso(), entry_id),
            )


class SQLiteSimClockRepository:
    """虚拟时钟与生活事件流仓库。

    ``upsert(clock)`` 以 character_id 为冲突键（一个角色一台时钟）；
    事件的 ``at`` 是虚拟时间，列表按虚拟时间倒序返回。
    """

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    def get(self, character_id: str) -> SimClock | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM sim_clock WHERE character_id = ?", (character_id,)
            ).fetchone()
        return _row_to_sim_clock(row) if row is not None else None

    def upsert(self, clock: SimClock) -> SimClock:
        now = utc_now_iso()
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO sim_clock "
                "(character_id, virtual_now, last_real_time, speed, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(character_id) DO UPDATE SET "
                "  virtual_now = excluded.virtual_now, "
                "  last_real_time = excluded.last_real_time, "
                "  speed = excluded.speed, updated_at = excluded.updated_at",
                (
                    clock.character_id,
                    clock.virtual_now,
                    clock.last_real_time,
                    float(clock.speed),
                    now,
                ),
            )
        stored = self.get(clock.character_id)
        assert stored is not None  # 刚刚写入，必然存在
        return stored

    def append_event(self, event: SimEvent) -> SimEvent:
        now = utc_now_iso()
        event_id = event.id or _new_id()
        at = str(_read_model_field(event, "at", "") or "") or now
        created_at = str(_read_model_field(event, "created_at", "") or "") or now
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO sim_events "
                "(id, character_id, at, kind, summary, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    event.character_id,
                    at,
                    event.kind,
                    event.summary,
                    created_at,
                ),
            )
        return _build_model(
            SimEvent,
            {
                "id": event_id,
                "character_id": event.character_id,
                "at": at,
                "kind": event.kind,
                "summary": event.summary,
                "created_at": created_at,
            },
        )

    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]:
        """按虚拟时间倒序列出生活事件（最新在前）。"""
        if limit < 0:
            raise ValueError("limit 必须非负")
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM sim_events WHERE character_id = ? "
                "ORDER BY at DESC, created_at DESC, id DESC LIMIT ?",
                (character_id, int(limit)),
            ).fetchall()
        return [_row_to_sim_event(row) for row in rows]

# ---------------------------------------------------------------------------
# 群聊仓库（群档案 + 群消息）
# ---------------------------------------------------------------------------


class SQLiteGroupChatRepository:
    """群聊仓储：群档案按 updated_at 倒序，群消息按时间正序。

    群与消息都以普通 dict 出入，字段与 ``schema_group.sql`` 一一对应：
    ``{id, name, avatar_color, member_ids, created_at, updated_at}`` /
    ``{id, group_id, role, speaker_id, speaker_name, content, created_at,
    metadata}``。消息的思考过程与附件放在 ``metadata`` 里，避免再加列。
    """

    def __init__(self, manager: ConnectionManager) -> None:
        self._manager = manager

    # -- 群 -------------------------------------------------------------
    @staticmethod
    def _row_to_group(row: sqlite3.Row) -> dict:
        try:
            member_ids = json.loads(row["member_ids_json"])
        except (TypeError, ValueError):
            member_ids = []
        if not isinstance(member_ids, list):
            member_ids = []
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "avatar_color": str(row["avatar_color"]),
            "member_ids": [str(item) for item in member_ids],
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_groups(self) -> list[dict]:
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_groups ORDER BY updated_at DESC, id"
            ).fetchall()
        return [self._row_to_group(row) for row in rows]

    def get_group(self, group_id: str) -> dict | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM chat_groups WHERE id = ?", (group_id,)
            ).fetchone()
        return self._row_to_group(row) if row is not None else None

    def save_group(self, group: dict) -> dict:
        """upsert 群档案；新建时补时间戳，更新时保留 created_at。"""
        group_id = str(group.get("id") or _new_id())
        now = utc_now_iso()
        member_ids = [str(item) for item in (group.get("member_ids") or [])]
        with self._manager.write() as conn:
            existing = conn.execute(
                "SELECT created_at FROM chat_groups WHERE id = ?", (group_id,)
            ).fetchone()
            created_at = (
                str(existing["created_at"])
                if existing is not None
                else str(group.get("created_at") or now)
            )
            updated_at = str(group.get("updated_at") or now)
            conn.execute(
                "INSERT INTO chat_groups "
                "(id, name, avatar_color, member_ids_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "  name = excluded.name, avatar_color = excluded.avatar_color, "
                "  member_ids_json = excluded.member_ids_json, "
                "  updated_at = excluded.updated_at",
                (
                    group_id,
                    str(group.get("name") or "群聊"),
                    str(group.get("avatar_color") or ""),
                    json.dumps(member_ids, ensure_ascii=False),
                    created_at,
                    updated_at,
                ),
            )
        saved = self.get_group(group_id)
        return saved if saved is not None else {
            "id": group_id,
            "name": str(group.get("name") or "群聊"),
            "avatar_color": str(group.get("avatar_color") or ""),
            "member_ids": member_ids,
            "created_at": created_at,
            "updated_at": updated_at,
        }

    def delete_group(self, group_id: str) -> None:
        """硬删除群及其消息（外键级联；显式再删一次兼容老库无外键）。"""
        with self._manager.write() as conn:
            conn.execute("DELETE FROM chat_group_messages WHERE group_id = ?", (group_id,))
            conn.execute("DELETE FROM chat_groups WHERE id = ?", (group_id,))

    def touch_group(self, group_id: str) -> None:
        """有新消息时把群顶到列表最前（只更新时间戳）。"""
        with self._manager.write() as conn:
            conn.execute(
                "UPDATE chat_groups SET updated_at = ? WHERE id = ?",
                (utc_now_iso(), group_id),
            )

    # -- 消息 -----------------------------------------------------------
    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict:
        try:
            metadata = json.loads(row["metadata_json"])
        except (TypeError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        return {
            "id": str(row["id"]),
            "group_id": str(row["group_id"]),
            "role": str(row["role"]),
            "speaker_id": str(row["speaker_id"]),
            "speaker_name": str(row["speaker_name"]),
            "content": str(row["content"]),
            "created_at": str(row["created_at"]),
            "metadata": metadata,
        }

    def list_messages(self, group_id: str, *, limit: int = 300) -> list[dict]:
        """取最近 limit 条（按时间正序返回，便于直接渲染）。"""
        if limit < 0:
            raise ValueError("limit 必须非负")
        with self._manager.read() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_group_messages WHERE group_id = ? "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                (group_id, int(limit)),
            ).fetchall()
        return [self._row_to_message(row) for row in reversed(rows)]

    def append_message(self, group_id: str, message: dict) -> dict:
        message_id = str(message.get("id") or _new_id())
        created_at = str(message.get("created_at") or utc_now_iso())
        metadata = message.get("metadata")
        metadata_json = json.dumps(metadata if isinstance(metadata, dict) else {}, ensure_ascii=False)
        with self._manager.write() as conn:
            conn.execute(
                "INSERT INTO chat_group_messages "
                "(id, group_id, role, speaker_id, speaker_name, content, created_at, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    message_id,
                    group_id,
                    str(message.get("role") or "assistant"),
                    str(message.get("speaker_id") or ""),
                    str(message.get("speaker_name") or ""),
                    str(message.get("content") or ""),
                    created_at,
                    metadata_json,
                ),
            )
        return {
            "id": message_id,
            "group_id": group_id,
            "role": str(message.get("role") or "assistant"),
            "speaker_id": str(message.get("speaker_id") or ""),
            "speaker_name": str(message.get("speaker_name") or ""),
            "content": str(message.get("content") or ""),
            "created_at": created_at,
            "metadata": metadata if isinstance(metadata, dict) else {},
        }

    def clear_messages(self, group_id: str) -> None:
        with self._manager.write() as conn:
            conn.execute("DELETE FROM chat_group_messages WHERE group_id = ?", (group_id,))

    def last_message(self, group_id: str) -> dict | None:
        with self._manager.read() as conn:
            row = conn.execute(
                "SELECT * FROM chat_group_messages WHERE group_id = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (group_id,),
            ).fetchone()
        return self._row_to_message(row) if row is not None else None


class InMemoryGroupChatRepository:
    """内存兜底：数据库不可用时群聊仍可用（进程内，重启即丢）。"""

    def __init__(self) -> None:
        import threading

        self._lock = threading.RLock()
        self._groups: dict[str, dict] = {}
        self._messages: dict[str, list[dict]] = {}

    def list_groups(self) -> list[dict]:
        with self._lock:
            return sorted(
                (dict(group) for group in self._groups.values()),
                key=lambda item: item.get("updated_at", ""),
                reverse=True,
            )

    def get_group(self, group_id: str) -> dict | None:
        with self._lock:
            group = self._groups.get(group_id)
            return dict(group) if group else None

    def save_group(self, group: dict) -> dict:
        with self._lock:
            group_id = str(group.get("id") or _new_id())
            now = utc_now_iso()
            existing = self._groups.get(group_id)
            saved = {
                "id": group_id,
                "name": str(group.get("name") or "群聊"),
                "avatar_color": str(group.get("avatar_color") or ""),
                "member_ids": [str(item) for item in (group.get("member_ids") or [])],
                "created_at": (existing or {}).get("created_at") or str(group.get("created_at") or now),
                "updated_at": str(group.get("updated_at") or now),
            }
            self._groups[group_id] = saved
            return dict(saved)

    def delete_group(self, group_id: str) -> None:
        with self._lock:
            self._groups.pop(group_id, None)
            self._messages.pop(group_id, None)

    def touch_group(self, group_id: str) -> None:
        with self._lock:
            group = self._groups.get(group_id)
            if group is not None:
                group["updated_at"] = utc_now_iso()

    def list_messages(self, group_id: str, *, limit: int = 300) -> list[dict]:
        with self._lock:
            rows = list(self._messages.get(group_id, []))
        return [dict(row) for row in rows[-int(limit):]] if limit else []

    def append_message(self, group_id: str, message: dict) -> dict:
        with self._lock:
            stored = {
                "id": str(message.get("id") or _new_id()),
                "group_id": group_id,
                "role": str(message.get("role") or "assistant"),
                "speaker_id": str(message.get("speaker_id") or ""),
                "speaker_name": str(message.get("speaker_name") or ""),
                "content": str(message.get("content") or ""),
                "created_at": str(message.get("created_at") or utc_now_iso()),
                "metadata": dict(message.get("metadata") or {}),
            }
            self._messages.setdefault(group_id, []).append(stored)
            return dict(stored)

    def clear_messages(self, group_id: str) -> None:
        with self._lock:
            self._messages.pop(group_id, None)

    def last_message(self, group_id: str) -> dict | None:
        with self._lock:
            rows = self._messages.get(group_id) or []
            return dict(rows[-1]) if rows else None
