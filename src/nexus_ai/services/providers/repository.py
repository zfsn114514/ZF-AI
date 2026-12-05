"""Provider 相关仓储：Provider 配置 + 角色→模型绑定。

设计原则
--------
* 面向抽象：``ProviderRepository`` / ``ModelBindingRepository`` 是协议，
  内存实现可直接使用，SQLite 实现由 Agent 02 的 ``Database`` 适配而来。
* 本模块不 ``import nexus_ai.db``；SQLite 适配器只接受"已构造好的连接管理器"，
  由工厂层负责注入（见 ``services/providers/__init__.py``）。
* 所有实现线程安全。
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from nexus_ai.core.models import ProviderConfig

__all__ = [
    "ProviderRepository",
    "InMemoryProviderRepository",
    "SQLiteProviderRepositoryAdapter",
    "ModelBinding",
    "ModelBindingRepository",
    "InMemoryModelBindingRepository",
    "SQLiteModelBindingRepository",
]

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    """当前时间（ISO8601 UTC），与持久层其他表的时间格式一致。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@runtime_checkable
class ProviderRepository(Protocol):
    """Provider 配置仓储协议。"""

    def list_all(self) -> list[ProviderConfig]: ...

    def get(self, provider_id: str) -> ProviderConfig | None: ...

    def save(self, config: ProviderConfig) -> ProviderConfig: ...

    def delete(self, provider_id: str) -> bool: ...


class InMemoryProviderRepository:
    """线程安全的内存仓储（V0.1 兜底；进程退出即丢弃）。"""

    def __init__(self, seed: list[ProviderConfig] | None = None) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, ProviderConfig] = {}
        for config in seed or []:
            self.save(config)

    def list_all(self) -> list[ProviderConfig]:
        with self._lock:
            return list(self._items.values())

    def get(self, provider_id: str) -> ProviderConfig | None:
        with self._lock:
            return self._items.get(provider_id)

    def save(self, config: ProviderConfig) -> ProviderConfig:
        if not config.id:
            config.id = uuid.uuid4().hex[:12]
        with self._lock:
            self._items[config.id] = config
        return config

    def delete(self, provider_id: str) -> bool:
        with self._lock:
            return self._items.pop(provider_id, None) is not None


class SQLiteProviderRepositoryAdapter:
    """把 Agent 02 的 ``SQLiteProviderRepository`` 适配到本模块的仓库协议。

    Agent 02 的方法名是 ``list()/save()/delete()``，本模块协议用
    ``list_all()``；适配层只做转接，不改语义、不加缓存。
    """

    def __init__(self, repository: object) -> None:
        self._repo = repository

    def list_all(self) -> list[ProviderConfig]:
        lister = getattr(self._repo, "list_all", None) or getattr(self._repo, "list")
        return list(lister())

    def get(self, provider_id: str) -> ProviderConfig | None:
        return self._repo.get(provider_id)  # type: ignore[attr-defined]

    def save(self, config: ProviderConfig) -> ProviderConfig:
        return self._repo.save(config)  # type: ignore[attr-defined]

    def delete(self, provider_id: str) -> bool:
        deleter = getattr(self._repo, "delete")
        deleter(provider_id)
        return True


# ---------------------------------------------------------------------------
# 角色 → 模型绑定（Agent 02 的 character_model_bindings 表）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelBinding:
    """角色与模型绑定关系。"""

    character_id: str
    provider_id: str
    model_id: str
    temperature: float = 0.7
    max_tokens: int = 2048


@runtime_checkable
class ModelBindingRepository(Protocol):
    """角色→模型绑定仓储协议。"""

    def list_all(self) -> list[ModelBinding]: ...

    def get(self, character_id: str) -> ModelBinding | None: ...

    def put(self, binding: ModelBinding) -> None: ...

    def delete(self, character_id: str) -> None: ...


class InMemoryModelBindingRepository:
    """内存绑定仓库（进程内生效，重启不保留）。"""

    def __init__(self, seed: list[ModelBinding] | None = None) -> None:
        self._lock = threading.RLock()
        self._items: dict[str, ModelBinding] = {}
        for binding in seed or []:
            self.put(binding)

    def list_all(self) -> list[ModelBinding]:
        with self._lock:
            return list(self._items.values())

    def get(self, character_id: str) -> ModelBinding | None:
        with self._lock:
            return self._items.get(character_id)

    def put(self, binding: ModelBinding) -> None:
        with self._lock:
            self._items[binding.character_id] = binding

    def delete(self, character_id: str) -> None:
        with self._lock:
            self._items.pop(character_id, None)


class SQLiteModelBindingRepository:
    """``character_model_bindings`` 表的 SQLite 适配器。

    * 表结构由 Agent 02（v3）提供，本模块**只按列名做映射**，列名缺失时
      按候选名回退，未知列一律忽略。
    * 表不存在时（Agent 02 尚未就绪）：读操作返回空，写操作退化为进程内
      内存存储并给出警告——功能可用，只是不落盘。
    * 只使用参数化 SQL，不拼接用户输入。
    """

    TABLE = "character_model_bindings"

    _COLUMN_CANDIDATES: dict[str, tuple[str, ...]] = {
        "character_id": ("character_id", "character"),
        "provider_id": ("provider_id", "provider"),
        "model_id": ("model_id", "model"),
        "temperature": ("temperature", "temp"),
        "max_tokens": ("max_tokens", "max_output_tokens"),
        # 表里的时间戳列（模型没有该字段，由仓储自动填充）
        "updated_at": ("updated_at",),
    }

    def __init__(
        self,
        connections: object,
        *,
        table: str = TABLE,
        fallback: InMemoryModelBindingRepository | None = None,
    ) -> None:
        self._connections = connections
        self._table = table
        self._fallback = fallback or InMemoryModelBindingRepository()
        self._lock = threading.RLock()
        self._columns: dict[str, str] | None = None
        self._table_ready: bool | None = None

    # -- 表结构探测 ----------------------------------------------------
    def _detect(self) -> bool:
        """探测表与列；返回表是否可用。"""
        if self._table_ready is not None:
            return self._table_ready
        with self._lock:
            if self._table_ready is not None:
                return self._table_ready
            try:
                with self._connections.read() as conn:  # type: ignore[attr-defined]
                    row = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                        (self._table,),
                    ).fetchone()
                    if row is None:
                        self._table_ready = False
                        logger.warning(
                            "表 %s 不存在（Agent 02 v3 未就绪）：绑定仅在内存中生效",
                            self._table,
                        )
                        return False
                    info = conn.execute(
                        f"PRAGMA table_info({self._table})"  # noqa: S608 - 表名常量
                    ).fetchall()
                    names = {str(r["name"]) for r in info}
                    mapping: dict[str, str] = {}
                    for field, candidates in self._COLUMN_CANDIDATES.items():
                        for candidate in candidates:
                            if candidate in names:
                                mapping[field] = candidate
                                break
                    self._columns = mapping
                    self._table_ready = True
                    return True
            except (sqlite3.Error, AttributeError, TypeError) as exc:
                logger.warning("探测 %s 表结构失败：%s", self._table, exc)
                self._table_ready = False
                return False

    # -- 协议实现 ------------------------------------------------------
    def list_all(self) -> list[ModelBinding]:
        if not self._detect():
            return self._fallback.list_all()
        cols = self._columns or {}
        try:
            with self._connections.read() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(
                    f"SELECT * FROM {self._table}"  # noqa: S608 - 表名常量
                ).fetchall()
        except sqlite3.Error as exc:
            logger.warning("读取 %s 失败：%s", self._table, exc)
            return self._fallback.list_all()

        result: list[ModelBinding] = []
        for row in rows:
            binding = self._row_to_binding(row, cols)
            if binding is not None:
                result.append(binding)
        return result

    def get(self, character_id: str) -> ModelBinding | None:
        if not self._detect():
            return self._fallback.get(character_id)
        cols = self._columns or {}
        char_col = cols.get("character_id")
        if not char_col:
            return self._fallback.get(character_id)
        try:
            with self._connections.read() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    f"SELECT * FROM {self._table} WHERE {char_col} = ?",  # noqa: S608
                    (character_id,),
                ).fetchone()
        except sqlite3.Error as exc:
            logger.warning("读取绑定失败：%s", exc)
            return self._fallback.get(character_id)
        if row is None:
            return None
        return self._row_to_binding(row, cols)

    def put(self, binding: ModelBinding) -> None:
        if not self._detect():
            self._fallback.put(binding)
            return
        cols = self._columns or {}
        required = ("character_id", "provider_id", "model_id")
        if not all(cols.get(name) for name in required):
            self._fallback.put(binding)
            return
        char_col = cols["character_id"]
        # 列清单与 SET 子句要分开：列清单是列名，SET 才是 "列 = ?"
        columns = [char_col]
        assignments: list[str] = []
        values: list[object] = []
        for name, value in (
            ("provider_id", binding.provider_id),
            ("model_id", binding.model_id),
            ("temperature", float(binding.temperature)),
            ("max_tokens", int(binding.max_tokens)),
        ):
            column = cols.get(name)
            if not column:
                continue
            columns.append(column)
            assignments.append(f"{column} = ?")
            values.append(value)
        # 时间戳列：模型里没有，由仓储填当前时间（表里是 NOT NULL）
        updated_col = cols.get("updated_at")
        if updated_col:
            columns.append(updated_col)
            assignments.append(f"{updated_col} = ?")
            values.append(_now_iso())
        placeholders = ", ".join("?" * (len(values) + 1))
        try:
            with self._connections.write() as conn:  # type: ignore[attr-defined]
                conn.execute(
                    f"INSERT INTO {self._table} ({', '.join(columns)}) "  # noqa: S608
                    f"VALUES ({placeholders}) "
                    f"ON CONFLICT({char_col}) DO UPDATE SET {', '.join(assignments)}",
                    # INSERT 用一份值，DO UPDATE SET 里的占位符再用一份
                    [binding.character_id, *values, *values],
                )
        except sqlite3.Error as exc:
            logger.warning("写入绑定失败：%s", exc)
            self._fallback.put(binding)

    def delete(self, character_id: str) -> None:
        if not self._detect():
            self._fallback.delete(character_id)
            return
        cols = self._columns or {}
        char_col = cols.get("character_id")
        if not char_col:
            self._fallback.delete(character_id)
            return
        try:
            with self._connections.write() as conn:  # type: ignore[attr-defined]
                conn.execute(
                    f"DELETE FROM {self._table} WHERE {char_col} = ?",  # noqa: S608
                    (character_id,),
                )
        except sqlite3.Error as exc:
            logger.warning("删除绑定失败：%s", exc)
            self._fallback.delete(character_id)

    # -- 内部 ----------------------------------------------------------
    def _row_to_binding(
        self, row: sqlite3.Row, cols: dict[str, str]
    ) -> ModelBinding | None:
        def value(field: str, default: object = None) -> object:
            col = cols.get(field)
            if not col:
                return default
            try:
                return row[col]
            except (IndexError, KeyError):
                return default

        character_id = value("character_id")
        if not character_id:
            return None
        try:
            temperature = float(value("temperature", 0.7) or 0.7)
        except (TypeError, ValueError):
            temperature = 0.7
        try:
            max_tokens = int(value("max_tokens", 2048) or 2048)
        except (TypeError, ValueError):
            max_tokens = 2048
        return ModelBinding(
            character_id=str(character_id),
            provider_id=str(value("provider_id", "") or ""),
            model_id=str(value("model_id", "") or ""),
            temperature=temperature,
            max_tokens=max_tokens,
        )
