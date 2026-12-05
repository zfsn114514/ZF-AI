"""角色仓库协议与内存兜底实现。

Agent 02 的 SQLite 仓库就绪后，由工厂切换为 ``CharacterRepository`` 的 SQLite
实现——本模块只定义协议与兜底，不关心存储细节（与 ``services.chat`` 的
仓库模式保持一致）。

协议约定
--------
* ``Character`` 来自 ``nexus_ai.core.models``（业务层统一导入源，与 UI 契约
  ``viewmodels.interfaces`` 逐字段同构）。
* 所有实现必须线程安全：服务层的读取走内存缓存，但初始加载与后台持久化
  会在工作线程中调用仓库。
* ``delete`` 幂等：删除不存在的 id 不抛异常。
"""
from __future__ import annotations

import threading
from dataclasses import replace
from typing import Protocol, runtime_checkable

from nexus_ai.core.models import Character

__all__ = ["CharacterRepository", "InMemoryCharacterRepository"]


@runtime_checkable
class CharacterRepository(Protocol):
    """角色档案仓库协议（Agent 02 提供 SQLite 实现）。"""

    def list_all(self) -> list[Character]:
        """返回全部角色（新建或从存储读取的实例均可）。"""
        ...

    def get(self, character_id: str) -> Character | None:
        """按 id 读取；不存在返回 None。"""
        ...

    def put(self, character: Character) -> None:
        """写入或覆盖（按 character.id）。"""
        ...

    def delete(self, character_id: str) -> None:
        """删除；幂等，不存在时不抛异常。"""
        ...

    def is_empty(self) -> bool:
        """存储是否为空（用于首次启动种子数据判断）。"""
        ...


def _copy(character: Character) -> Character:
    """浅拷贝并复制可变字段，隔离仓库存储与调用方持有的实例。"""
    return replace(character, tags=list(character.tags))


class InMemoryCharacterRepository:
    """内存兜底仓库：进程内 dict 存储，线程安全，独立可用。"""

    def __init__(self) -> None:
        self._store: dict[str, Character] = {}
        self._lock = threading.RLock()

    def list_all(self) -> list[Character]:
        with self._lock:
            return [_copy(c) for c in self._store.values()]

    def get(self, character_id: str) -> Character | None:
        with self._lock:
            found = self._store.get(character_id)
            return _copy(found) if found is not None else None

    def put(self, character: Character) -> None:
        if not character.id:
            raise ValueError("repository.put 要求 character.id 已生成")
        with self._lock:
            self._store[character.id] = _copy(character)

    def delete(self, character_id: str) -> None:
        with self._lock:
            self._store.pop(character_id, None)

    def is_empty(self) -> bool:
        with self._lock:
            return not self._store
