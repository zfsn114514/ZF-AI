"""ZF AI 长期记忆服务。

公共入口
--------
:func:`create_memory_service`
    创建 ``MemoryService`` 实现（``runtime.registry`` 按此约定名探测）。
:class:`MemoryServiceImpl`
    服务实现，可直接用自定义仓库构造（测试用）。
:func:`extract_candidates`
    启发式记忆提取算法（可独立使用与测试）。

接线
----
优先探测 Agent 02 的持久层（``nexus_ai.db.Database``），并**通过
``core.config`` 解析数据库路径**——不自行拼接 ``%APPDATA%``，保证
``NEXUS_AI_HOME`` 重定向对全部模块一致生效。

探测失败（模块未就绪、建表失败、仓库协议不符）时退回内存仓库，
功能可用但重启不保留，并在日志中明确标注。
"""
from __future__ import annotations

import logging
from typing import Any

from nexus_ai.ui.viewmodels.interfaces import MemoryService

from .extract import (
    DEFAULT_DEDUP_THRESHOLD,
    Candidate,
    extract_candidates,
    similarity,
)
from .service import (
    VALID_KINDS,
    InMemoryMemoryRepository,
    MemoryRepositoryLike,
    MemoryServiceImpl,
)

_logger = logging.getLogger(__name__)

__all__ = [
    "VALID_KINDS",
    "Candidate",
    "DEFAULT_DEDUP_THRESHOLD",
    "InMemoryMemoryRepository",
    "MemoryRepositoryLike",
    "MemoryServiceImpl",
    "create_memory_service",
    "extract_candidates",
    "similarity",
]


def _resolve_db_path(override: Any) -> Any:
    """解析数据库路径：显式 override > core.config 解析结果 > None。"""
    if override is not None:
        return override
    try:
        from nexus_ai.core.config import get_app_paths  # noqa: PLC0415

        return get_app_paths().db_path
    except Exception:  # noqa: BLE001 - 配置模块未就绪时交由下方兜底
        _logger.debug("core.config 不可用，无法解析数据库路径", exc_info=True)
        return None


def _try_sqlite_service(db_path: Any) -> MemoryServiceImpl | None:
    """尝试用 SQLite 仓库构造记忆服务；任何一步失败返回 None。"""
    try:
        from nexus_ai.db import Database  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        _logger.debug("nexus_ai.db 不可用，记忆服务将使用内存仓库")
        return None

    resolved = _resolve_db_path(db_path)
    if resolved is None:
        _logger.debug("无法解析数据库路径，记忆服务将使用内存仓库")
        return None

    try:
        db = Database(resolved)
    except Exception:  # noqa: BLE001 - 建表/迁移失败都退回内存
        _logger.warning("Database(%s) 构造失败，记忆服务回退内存仓库", resolved, exc_info=True)
        return None

    repository = getattr(db, "memories", None)
    if repository is None:
        # 兼容另一种接线：Database 自身即记忆仓库
        if all(hasattr(db, name) for name in ("list", "get", "add", "update", "delete")):
            repository = db
        else:
            _logger.warning("Database 未暴露 memories 仓库，记忆服务回退内存仓库")
            return None

    # 历史消息读取器：提取候选记忆的数据来源
    messages = getattr(db, "messages", None)
    message_source = None
    if messages is not None and hasattr(messages, "list_by_character"):
        def message_source(character_id: str) -> list:  # noqa: F811
            return list(messages.list_by_character(character_id, limit=500, offset=0))

    _logger.info("记忆服务：使用 SQLite 仓库（%s）", resolved)
    return MemoryServiceImpl(repository, message_source)


def create_memory_service(
    *,
    db_path: Any = None,
    repository: MemoryRepositoryLike | None = None,
    message_source: Any = None,
    prefer_sqlite: bool = True,
) -> MemoryServiceImpl:
    """创建记忆服务。

    :param db_path: 覆盖数据库路径（默认由 ``core.config.get_app_paths()`` 决定）。
    :param repository: 显式注入仓库（测试用，注入后跳过全部探测）。
    :param message_source: 显式注入历史消息读取器。
    :param prefer_sqlite: False 时强制内存仓库。
    """
    if repository is not None:
        return MemoryServiceImpl(repository, message_source)

    if prefer_sqlite:
        service = _try_sqlite_service(db_path)
        if service is not None:
            return service

    _logger.info("记忆服务：使用内存仓库兜底（重启后数据不保留）")
    return MemoryServiceImpl(InMemoryMemoryRepository(), message_source)

