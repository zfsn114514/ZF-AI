"""群聊仓储解析：优先用装配层注入的 SQLite 仓储，缺失时退回内存实现。"""
from __future__ import annotations

from typing import Any

__all__ = ["resolve_repository"]


def resolve_repository(repository: Any = None) -> Any:
    """返回可用的群聊仓储（幂等，不会重复建连接）。"""
    if repository is not None:
        return repository
    from nexus_ai.db.repositories import InMemoryGroupChatRepository

    return InMemoryGroupChatRepository()
